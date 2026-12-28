import React, { useEffect, useState } from 'react';
import { PiRpcApi, Team, WorkState } from './api';

interface Entry {
  id: string;
  type: string;
  name?: string;
  summary?: string;
  message?: { role: string; content: string | { type: string; text?: string; name?: string }[] };
}
interface TreeNode { entry: Entry; children: TreeNode[]; label?: string }

function describe(node: TreeNode) {
  const e = node.entry;
  const content = e.message?.content;
  const body = Array.isArray(content)
    ? content.map(b => b.text || b.name || '').join('') : content;
  return body || node.label || e.summary || e.name || e.type;
}

export function SessionTree({ api, fork, locked }: {
  api: PiRpcApi;
  fork: (id: string) => void;
  locked: boolean;
}) {
  const [data, setData] = useState<{tree: TreeNode[]; leafId: string}>();
  const [error, setError] = useState('');
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [selected, select] = useState<TreeNode>();
  const [filter, setFilter] = useState('');
  const reload = async () => {
    try {
      const tree = await api.command<{tree: TreeNode[]; leafId: string}>({ type: 'get_tree' });
      setData(tree);
      setError('');
      select(undefined);
    } catch (e) { setError(String(e)); }
  };
  useEffect(() => { void reload(); }, [api, locked]);
  const rows: React.ReactNode[] = [];
  const stack = (data?.tree || []).map(node => ({node, depth: 0})).reverse();
  while (stack.length) {
    const {node, depth} = stack.pop()!;
    const {entry, children} = node;
    const title = describe(node);
    const role = entry.message?.role || entry.type;
    const branch = children.length > 1;
    if (!filter || (title + role).toLowerCase().includes(filter.toLowerCase())) {
      rows.push(<div className="pi-node" key={entry.id} style={{marginLeft: Math.min(depth, 10) * 14}}
        aria-current={data?.leafId === entry.id}>
        {children.length > 0 && <button title="折叠或展开" onClick={() => {
          const next = new Set(closed);
          if (!next.delete(entry.id)) next.add(entry.id);
          setClosed(next);
        }}>{closed.has(entry.id) ? '▸' : branch ? '⑂' : '│'}</button>}
        <button title={title.slice(0, 200)} onClick={() => select(node)}>
          <small>{data?.leafId === entry.id ? '当前 · ' : ''}{role}{branch ? ' · ' + children.length + ' 分支' : ''}</small>
          <span>{title.slice(0, 120)}</span>
        </button>
      </div>);
    }
    if (filter || !closed.has(entry.id)) {
      for (let i = children.length - 1; i >= 0; i--) {
        stack.push({node: children[i], depth: depth + (branch ? 1 : 0)});
      }
    }
  }
  return <>
    <div className="pi-history-head">当前会话树
      <button onClick={() => setClosed(new Set())}>全部展开</button>
      <button onClick={reload}>刷新</button>
    </div>
    <input className="pi-rpc-input" placeholder="搜索节点" value={filter} onChange={e => setFilter(e.target.value)} />
    {error && <p role="alert">{error}</p>}
    {selected && <section className="pi-node-view">
      <button onClick={() => select(undefined)}>关闭预览</button>
      {selected.entry.message?.role === 'user' && <button disabled={locked}
        onClick={() => fork(selected.entry.id)}>从该提问前分支</button>}
      <pre>{JSON.stringify(selected.entry, (k,v) =>
        ['data','thinkingSignature','signature'].includes(k) ? undefined : v, 2)}</pre>
    </section>}
    {rows.length ? rows : <p>{data ? '暂无匹配节点' : '正在加载…'}</p>}
  </>;
}

interface TeamProps {
  work: WorkState;
  act: (change: Record<string, unknown>) => Promise<void>;
  draft: (text: string) => void;
}

const labels: Record<string, string> = {
  waiting: '等待', running: '运行中', cancelled: '已停止', failed: '失败',
  interrupted: '中断', done: '完成'
};

export function TeamPanel({work, act, draft}: TeamProps) {
  const [goal, setGoal] = useState('');
  const [parts, setParts] = useState('定位影响范围和代码依赖\n分析实现步骤与潜在风险\n设计回归测试及验收清单');
  const [saving, setSaving] = useState(false);
  const handoff = (team: Team) => draft(work.handoff + '\n项目目标：' + team.goal + '\n协调报告：\n' + team.report);
  return <div className="pi-rpc-config-body pi-team">
    <h3>团队任务</h3>
    <p>当前模型 · 最多 2 名只读子代理并行，完成后由协调代理汇总。关闭页面后服务端继续工作。</p>
    <textarea className="pi-rpc-input" placeholder="项目目标和验收条件" rows={3}
      value={goal} onChange={e => setGoal(e.target.value)} />
    <label>每行一项分工，最多 12 项
      <textarea className="pi-rpc-input" rows={5} value={parts} onChange={e => setParts(e.target.value)} />
    </label>
    <button className="pi-rpc-button pi-rpc-primary" disabled={saving || !goal.trim() || !parts.trim()}
      onClick={async () => {
        setSaving(true);
        try { await act({action:'team',goal,parts}); setGoal(''); }
        catch { /* Parent displays the request error. */ }
        finally { setSaving(false); }
      }}>启动协作</button>
    {work.teams.map(team => <section key={team.id}>
      <strong>{team.goal}</strong>
      <p>{team.model} · {new Date(team.created * 1000).toLocaleString()}</p>
      <progress max={team.jobs.length + 1} value={team.jobs.filter(j => j.status === 'done').length + Number(team.status === 'done')} />
      <span> {labels[team.status]}</span>
      {team.jobs.map((j,i) => <details key={i}>
        <summary>{labels[j.status]} · {j.task}</summary><pre>{j.report}</pre>
      </details>)}
      {team.report && <details><summary>协调报告</summary><pre>{team.report}</pre></details>}
      {team.status === 'running' ?
        <button onClick={() => void act({action:'cancel',id:team.id}).catch(() => {})}>停止任务</button> :
        <>
          {team.status === 'done' ? <button onClick={() => handoff(team)}>交接到主会话草稿</button> :
            <button onClick={() => void act({action:'restart',id:team.id}).catch(() => {})}>从检查点恢复</button>}
          <button onClick={() => {
            if (window.confirm('删除此任务及报告？')) void act({action:'delete',id:team.id}).catch(() => {});
          }}>删除</button>
        </>}
    </section>)}
  </div>;
}

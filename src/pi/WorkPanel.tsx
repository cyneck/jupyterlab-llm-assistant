import React, { useEffect, useState } from 'react';
import { PiRpcApi, Team, WorkState, Expert, TeamMode, PiModelInfo } from './api';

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
  models: PiModelInfo[];
  work: WorkState;
  act: (change: Record<string, unknown>) => Promise<void>;
  draft: (text: string) => void;
}

const labels: Record<string, string> = {
  blocked: '等待前序', waiting: '等待', running: '运行中', cancelled: '已停止', failed: '失败',
  interrupted: '中断', done: '完成'
};

const modes: Record<TeamMode, {title: string; scene: string; flow: string; members: Expert[]}> = {
  parallel: {
    title: '并行会诊', scene: '排障 · 方案评审', flow: '各专家独立分析，协调者对比结论并指出分歧。',
    members: [
      {role:'代码研究员', task:'定位影响范围、相关文件与依赖'},
      {role:'风险分析师', task:'识别失败场景和回滚风险'},
      {role:'测试专家', task:'设计回归测试与验收清单'}
    ]
  },
  pipeline: {
    title: '串行流水线', scene: '需求 · 设计 · 验收', flow: '按名单逐项交接，后序专家读取前序报告。失败时暂停后续步骤。',
    members: [
      {role:'产品专家', task:'澄清需求边界和验收标准'},
      {role:'架构师', task:'依据需求给出接口、模块和迁移方案'},
      {role:'质量专家', task:'逐条核对需求与设计，补充验收用例'}
    ]
  },
  lead: {
    title: '负责人统筹', scene: '跨模块 · 长周期项目', flow: '首位专家先拆解里程碑，其余专家根据规划并行细化，协调者汇总依赖。',
    members: [
      {role:'技术负责人', task:'拆解目标，确定接口契约、关键路径与检查点'},
      {role:'前端专家', task:'按规划细化交互状态和接口调用'},
      {role:'后端专家', task:'按规划细化数据模型和 API'},
      {role:'交付专家', task:'制定分阶段验证、回滚与交接计划'}
    ]
  },
  worktree: {
    title:'隔离开发', scene:'独立模块 · 并行编码', flow:'每人从同一 HEAD 创建独立 Git 工作树。系统检查并应用专家补丁，不含未提交修改，不自动提交或合并。',
    members:[
      {role:'功能开发工程师',task:'实现目标功能的最小代码修改，不修改测试'},
      {role:'测试工程师',task:'为验收标准编写回归用例，只修改测试文件'}
    ]
  }
};

export function TeamPanel({work, act, draft, models}: TeamProps) {
  const [goal, setGoal] = useState('');
  const [mode, setMode] = useState<TeamMode>('parallel');
  const [rosters, setRosters] = useState<Partial<Record<TeamMode, Expert[]>>>({});
  const [saving, setSaving] = useState(false);
  const [tracking, setTracking] = useState(false);
  const panel = React.useRef<HTMLDivElement>(null);
  const showTasks = (value: boolean) => {
    setTracking(value);
    panel.current?.scrollTo(0, 0);
  };
  const experts = rosters[mode] || modes[mode].members;
  const update = (members: Expert[]) => setRosters(prev => ({...prev, [mode]:members}));
  const edit = (i: number, fields: Partial<Expert>) =>
    update(experts.map((member,j) => i === j ? {...member,...fields} : member));
  const handoff = (team: Team) => draft([work.handoff, '项目目标：' + team.goal,
    ...team.jobs.filter(j => j.worktree).map(j => j.role + ' · ' + j.worktree + '\n' + j.changes),
    '协调报告：\n' + team.report].join('\n'));
  return <div ref={panel} className="pi-rpc-config-body pi-team">
    <div className="pi-scope pi-team-tabs">
      <button aria-pressed={!tracking} onClick={() => showTasks(false)}>组建团队</button>
      <button aria-pressed={tracking} onClick={() => showTasks(true)}>任务进度 · {work.teams.length}</button>
    </div>
    <div hidden={tracking}>
      <textarea className="pi-rpc-input" placeholder="项目目标和验收条件" rows={3}
        value={goal} onChange={e => setGoal(e.target.value)} />
      <div className="pi-mode-grid">
        {(Object.keys(modes) as TeamMode[]).map(key => <button key={key} aria-pressed={mode===key}
          onClick={() => setMode(key)}>
          <strong>{modes[key].title}</strong><small>{modes[key].scene}</small>
        </button>)}
      </div>
      <p>{modes[mode].flow}</p>
      <div className="pi-history-head">专家阵容 · {experts.length}/12
        <button onClick={() => update(modes[mode].members)}>恢复预设</button>
      </div>
      {experts.map((member,i) => <div className="pi-expert" key={i}>
        <div>
          <small>{mode==='lead' && !i ? '负责人' : i+1}</small>
          <input aria-label={'专家角色 '+(i+1)} value={member.role} maxLength={64} placeholder="专家角色"
            onChange={e => edit(i,{role:e.target.value})}/>
          <button title="上移" disabled={!i} onClick={() => {
            const next = [...experts];
            [next[i-1],next[i]] = [next[i],next[i-1]];
            update(next);
          }}>↑</button>
          <button title="移除专家" disabled={experts.length <= (mode==='lead'?2:1)}
            onClick={() => update(experts.filter((_,j) => j!==i))}>×</button>
        </div>
        <textarea className="pi-rpc-input" aria-label={'专家职责 '+(i+1)} rows={2} placeholder="职责、范围与交付物"
          value={member.task} onChange={e => edit(i,{task:e.target.value})}/>
        {mode==='worktree' && <div>
          <label><input type="checkbox" checked={!!member.readOnly}
            onChange={e => edit(i,{readOnly:e.target.checked})}/>只读</label>
          {!member.readOnly && <input aria-label={'可写路径 '+(i+1)} value={member.scope || ''}
            placeholder="可写文件或目录，留空为整个工作树" onChange={e => edit(i,{scope:e.target.value})}/>}
        </div>}
        <select aria-label={'专家模型 '+(i+1)} className="pi-rpc-select"
          value={member.model ? JSON.stringify([member.provider,member.model]) : ''}
          onChange={e => {
            const [provider,model] = e.target.value ? JSON.parse(e.target.value) : [];
            edit(i,{model,provider});
          }}>
          <option value="">跟随当前模型</option>
          {models.map(m => <option key={m.provider+'/'+m.id} value={JSON.stringify([m.provider,m.id])}>{m.provider} / {m.id}</option>)}
        </select>
      </div>)}
      <button className="pi-rpc-link" disabled={experts.length>=12}
        onClick={() => update([...experts,{role:'',task:''}])}>＋ 添加专家</button>
      <div className="pi-history-head">
        <small>{mode==='worktree' ? '独立补丁' : '只读分析'} · {mode==='pipeline' ? '串行' : '最多 2 人并行'} · 协调者汇总</small>
        <button className="pi-rpc-button pi-rpc-primary"
          disabled={saving || !goal.trim() || experts.some(e => !e.role.trim() || !e.task.trim())}
          onClick={async () => {
            if (mode==='worktree' && !window.confirm('将创建 ' + experts.filter(e => !e.readOnly).length + ' 个独立分支和工作树，并在其中应用补丁。继续？')) return;
            setSaving(true);
            try { await act({action:'team',goal,mode,experts,confirmWorktree:mode==='worktree'}); setGoal(''); showTasks(true); }
            catch { /* The panel displays server errors. */ }
            finally { setSaving(false); }
          }}>启动协作</button>
      </div>
    </div>
    {tracking && !work.teams.length && <p>还没有团队任务。</p>}
    {tracking && work.teams.map(team => <section key={team.id}>
      <small>{modes[team.mode || 'parallel'].title} · {team.jobs.length} 人</small>
      <strong>{team.goal}</strong>
      <button onClick={() => {
        const key = team.mode || 'parallel';
        setMode(key);
        setRosters(prev => ({ ...prev, [key]: team.jobs.map(({role,task,model,provider,scope,readOnly}) =>
          ({role:role || '研究员', task, model, provider, scope, readOnly})) }));
        showTasks(false);
      }}>复用阵容</button>
      <p>{team.model} · {new Date(team.created * 1000).toLocaleString()}</p>
      <progress max={team.jobs.length + 1} value={team.jobs.filter(j => j.status === 'done').length + Number(team.status === 'done')} />
      <span> {labels[team.status]}</span>
      {team.jobs.map((j,i) => <details key={i}>
        <summary>{labels[j.status]} · {j.role || '研究员'} · {j.task}</summary>
        <small>{j.model || team.model} · {team.mode==='worktree' && !j.readOnly ? '可写 ' + (j.scope || '独立工作树') : '只读'}</small>
        {j.worktree && <pre>{j.branch}{'\n'}{j.worktree}{'\n'}{j.changes}</pre>}
        <pre>{j.report}</pre>
      </details>)}
      {team.report && <details><summary>协调报告</summary><pre>{team.report}</pre></details>}
      {team.status === 'running' ?
        <button onClick={() => void act({action:'cancel',id:team.id}).catch(() => {})}>停止任务</button> :
        <>
          {team.status === 'done' ? <button onClick={() => handoff(team)}>交接到主会话草稿</button> :
            <button onClick={() => void act({action:'restart',id:team.id}).catch(() => {})}>从检查点恢复</button>}
          <button onClick={() => {
            if (window.confirm('删除任务和报告？已有 Git 工作树及分支会保留。')) void act({action:'delete',id:team.id}).catch(() => {});
          }}>删除</button>
        </>}
    </section>)}
  </div>;
}

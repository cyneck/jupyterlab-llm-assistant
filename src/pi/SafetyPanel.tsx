import React, { useState } from 'react';

type Policy = {
  mode: string; protected: string[]; maxOps: number; maxFiles: number; failures: number; minutes: number;
};
type Entry = { actor: string; action: string; paths: string[]; task: string };
type Checkpoint = Entry & { id: string; time: number; root: string };
export interface SafetyState {
  policy: Policy;
  stopped: boolean;
  protected: string[];
  locks: {actor: string; path: string}[];
  pending: (Entry & {id: string; expires: number; reason: string; diff: string; root: string})[];
  events: (Entry & {time: number; outcome: string})[];
  history: Checkpoint[];
}

type Props = { state: SafetyState; act: (change: Record<string, unknown>) => void };
const date = (time: number) => new Date(time * 1000).toLocaleString();
const actions: Record<string, string> = {
  read:'读取', list:'列目录', search:'搜索', command:'只读命令', write:'写入',
  edit:'编辑', trash:'移至回收站', patch:'应用补丁'
};

export function Approvals({state, act}: Props) {
  if (!state.pending.length) return null;
  return <div className="pi-approvals" aria-live="polite">
    {state.pending.map(c => <section key={c.id}>
      <strong>等待审批 · {c.actor} · {actions[c.action]}</strong>
      <p>{c.reason} · {date(c.expires)} 前有效</p>
      <small>{c.root} · {c.task.slice(0,8)}</small>
      <div>{c.paths.join('、')}</div>
      <details><summary>查看变更预览（限长，敏感行已隐藏）</summary>
        <pre>{c.diff || '无可显示的差异，请核实后再授权。'}</pre>
      </details>
      <button className="pi-rpc-button" onClick={() => act({action:'decide',id:c.id,allow:false})}>拒绝</button>
      <button className="pi-rpc-button pi-rpc-primary" onClick={() => act({action:'decide',id:c.id,allow:true})}>仅允许这一次</button>
    </section>)}
  </div>;
}

const limits = [
  ['maxFiles','每次变更文件数',20], ['maxOps','任务工具调用次数',500],
  ['failures','连续失败次数',10], ['minutes','任务时长（分钟）',60]
] as const;

function PolicyForm({state, act}: Props) {
  const [draft, set] = useState(state.policy);
  const [paths, setPaths] = useState(draft.protected.join('\n'));
  return <form onSubmit={e => {
    e.preventDefault();
    act({action:'save', policy:{...draft, protected:paths.split('\n').map(p => p.trim()).filter(Boolean)}});
  }}>
    <label>代理文件权限
      <select className="pi-rpc-select" value={draft.mode} onChange={e => set({...draft,mode:e.target.value})}>
        <option value="safe">标准保护 · 高风险变更需审批</option>
        <option value="review">严格保护 · 每次写入需审批</option>
        <option value="readonly">只读 · 禁止代理写入</option>
      </select>
    </label>
    <p>所有模式均停用任意 Shell、Notebook 执行、MCP 和第三方扩展。标准模式下覆盖、删除、批量改动和可疑脚本需单次审批。</p>
    <details><summary>始终保护的目录与文件</summary><p>{state.protected.join('、')}</p></details>
    <label>附加保护路径 · 禁止读写
      <textarea className="pi-rpc-input" value={paths} rows={3} placeholder={'每行一个工作区相对路径，例如 private'}
        onChange={e => setPaths(e.target.value)}/>
    </label>
    <h4>任务限制</h4>
    {limits.map(([key,title,max]) => <label key={key}>{title}
      <input type="number" required min={1} max={max} value={draft[key] || ''}
        onChange={e => set({...draft,[key]:Number(e.target.value)})}/>
    </label>)}
    <p>策略对当前服务的所有团队和会话生效。保存会撤销待审批操作，时长设置从下一任务生效。</p>
    <button className="pi-rpc-button pi-rpc-primary">保存策略</button>
  </form>;
}

export function SafetyPanel({state, act}: Props) {
  const [tab, select] = useState('策略');
  const [filter, setFilter] = useState('');
  const restore = (item: Checkpoint, kind: string, name?: string) => {
    const scope = kind === 'file' ? name : kind === 'agent' ? item.actor + ' 在此任务的全部改动'
      : kind === 'task' ? '此任务的全部改动' : item.paths.join('、');
    if (window.confirm('仅在 ' + item.root + ' 内回滚 ' + scope + '？将撤销新增文件并备份当前版本，遇到冲突则停止。')) {
      act({action:'restore', id:item.id, kind, name});
    }
  };
  const matches = (item: Entry) => [item.actor,item.task,...item.paths].join(' ').toLowerCase().includes(filter.toLowerCase());
  const history = state.history.filter(matches);
  return <div className="pi-rpc-config-body pi-team pi-safety">
    <div className="pi-scope pi-team-tabs">
      {['策略','检查点','审计'].map(t => <button key={t} aria-pressed={t===tab} onClick={() => select(t)}>{t}</button>)}
    </div>
    {tab==='策略' ? <PolicyForm key={JSON.stringify(state.policy)} state={state} act={act}/> :
      <input className="pi-rpc-input" placeholder="筛选文件、执行者或任务 ID" value={filter} onChange={e => setFilter(e.target.value)} />}
    {tab==='检查点' && <>
      <p>最近 100 个检查点，含回收站。按任务或专家回滚仅影响所选工作树。</p>
      {!history.length && <p>暂无匹配检查点</p>}
      {history.map(h => <details key={h.id}>
        <summary>{actions[h.action] || h.action} · {h.paths.join('、')} · {h.actor}</summary>
        <small>{date(h.time)} · {h.root} · 任务 {h.task.slice(0,8)}</small>
        {h.paths.map(n => <p key={n}><button disabled={state.stopped} onClick={() => restore(h,'file',n)}>恢复文件</button> {n}</p>)}
        <button disabled={state.stopped} onClick={() => restore(h,'checkpoint')}>回滚检查点</button>
        <button disabled={state.stopped} onClick={() => restore(h,'agent')}>回滚此执行者</button>
        <button disabled={state.stopped} onClick={() => restore(h,'task')}>回滚任务</button>
      </details>)}
    </>}
    {tab==='审计' && <>
      <h4>写入锁 · {state.locks.length}</h4>
      {state.locks.map(l => <p key={l.path}>{l.actor} · {l.path}</p>)}
      <h4>最近 150 条操作</h4>
      {state.events.filter(matches).map((e,i) => <section key={i}>
        <strong>{e.actor} · {actions[e.action] || e.action} · {e.outcome}</strong>
        <div>{e.paths.join('、')}</div><small>{date(e.time)} · {e.task.slice(0,8)}</small>
      </section>)}
    </>}
  </div>;
}

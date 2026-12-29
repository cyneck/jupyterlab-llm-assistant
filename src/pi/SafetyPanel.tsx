import React, { useState } from 'react';
import type { PiModelInfo } from './api';

type Reviewer = { enabled: boolean; provider: string; model: string; prompt: string; timeout: number };
type Policy = {
  readOnlyPaths: string[]; autoInitGit: boolean; reviewer: Reviewer;
  mode: string; protected: string[]; maxOps: number; maxFiles: number; failures: number; minutes: number;
};
type Entry = { actor: string; action: string; paths: string[]; task: string };
type Checkpoint = Entry & { id: string; time: number; root: string };
export interface SafetyState {
  policy: Policy;
  stopped: boolean;
  protected: string[];
  locks: {actor: string; path: string}[];
  pending: (Entry & {id: string; expires: number; reason: string; reviewing: boolean; reviewNote?: string; diff: string; root: string})[];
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
      <strong>{c.reviewing ? '审批代理审核中' : '等待人工审批'} · {c.actor} · {actions[c.action]}</strong>
      <p>{c.reason} · {date(c.expires)} 前有效</p>
      {c.reviewNote && <p>审核意见 · {c.reviewNote}</p>}
      <small>{c.root} · {c.task.slice(0,8)}</small>
      <div>{c.paths.join('、')}</div>
      <details><summary>查看变更预览（限长，敏感行已隐藏）</summary>
        <pre>{c.diff || '无可显示的差异，请核实后再授权。'}</pre>
      </details>
      <button className="pi-rpc-button" onClick={() => act({action:'decide',id:c.id,allow:false})}>拒绝</button>
      <button disabled={c.reviewing} className="pi-rpc-button pi-rpc-primary" onClick={() => act({action:'decide',id:c.id,allow:true})}>仅允许这一次</button>
    </section>)}
  </div>;
}

const limits = [
  ['maxFiles','每次变更文件数',20], ['maxOps','任务工具调用次数',500],
  ['failures','连续失败次数',10], ['minutes','任务时长（分钟）',60]
] as const;

function ReviewerForm({state, act, models}: Props & {models: PiModelInfo[]}) {
  const [draft, set] = useState(state.policy.reviewer);
  const available = models.some(m => m.provider === draft.provider && m.id === draft.model);
  const selected = draft.model ? JSON.stringify([draft.provider, draft.model]) : '';
  return <form onSubmit={e => {
    e.preventDefault();
    act({action:'save', policy:{reviewer:draft}});
  }}>
    <label>启用自动审批
      <input type="checkbox" checked={draft.enabled} onChange={e => set({...draft,enabled:e.target.checked})}/>
    </label>
    <p>审批代理使用独立会话，不能调用工具。启用后，审批模型会收到文件变更前后的内容或受控命令。</p>
    <label>审批模型
      <select className="pi-rpc-select" value={selected}
        onChange={e => {
          const [provider,model] = e.target.value ? JSON.parse(e.target.value) : ['',''];
          set({...draft,provider,model});
        }}>
        <option value="">跟随主任务模型（默认）</option>
        {!available && selected && <option value={selected}>{draft.provider} / {draft.model}（当前不可用）</option>}
        {models.map(m => <option key={m.provider+'/'+m.id} value={JSON.stringify([m.provider,m.id])}>{m.provider} / {m.id}</option>)}
      </select>
    </label>
    {!selected && <p>切换主任务模型后，后续审批也会切换。团队使用启动时的主模型。若希望审核内容留在本机，请固定选择本地模型。</p>}
    <label>补充系统提示词
      <textarea className="pi-rpc-input" rows={6} maxLength={4000} value={draft.prompt}
        placeholder="例如，涉及生产配置或数据库迁移时转人工复核。"
        onChange={e => set({...draft,prompt:e.target.value})}/>
    </label>
    <label>超时（秒）
      <input type="number" required min={5} max={180} value={draft.timeout || ''}
        onChange={e => set({...draft,timeout:Number(e.target.value)})}/>
    </label>
    <p>拒绝会终止操作。超时、结果无效、疑似敏感或内容过长时转人工。严格模式、删除、整文件覆盖与批量变更始终需要人工确认。审核不能开放任意命令执行权限。</p>
    <button className="pi-rpc-button pi-rpc-primary">保存审批配置</button>
  </form>;
}

const splitPaths = (input: string) => input.split('\n').map(p => p.trim()).filter(Boolean);

function PolicyForm({state, act}: Props) {
  const [draft, set] = useState(state.policy);
  const [readOnly, setReadOnly] = useState((draft.readOnlyPaths || []).join('\n'));
  const [paths, setPaths] = useState(draft.protected.join('\n'));
  return <form onSubmit={e => {
    e.preventDefault();
    if (!draft.reviewer) {
      act({action:'save',policy:{...draft,protected:splitPaths(paths)}});
      return;
    }
    const {mode,autoInitGit,maxFiles,maxOps,failures,minutes} = draft;
    act({action:'save', policy:{mode,autoInitGit,maxFiles,maxOps,failures,minutes,
      readOnlyPaths:splitPaths(readOnly), protected:splitPaths(paths)}});
  }}>
    <label>代理文件权限
      <select className="pi-rpc-select" value={draft.mode} onChange={e => set({...draft,mode:e.target.value})}>
        <option value="safe">标准保护 · 高风险变更需审批</option>
        <option value="review">严格保护 · 每次写入需审批</option>
        <option value="readonly">只读 · 禁止代理写入</option>
      </select>
    </label>
    <p>任意 Shell、Notebook 执行、MCP 和第三方扩展均已停用。独立审批代理{draft.reviewer?.enabled ? '已开启' : '未开启'}。</p>
    {draft.reviewer ? <>
    <label>自动初始化本地 Git 仓库
      <input type="checkbox" checked={draft.autoInitGit} onChange={e => set({...draft,autoInitGit:e.target.checked})}/>
    </label>
    <p>仅对非仓库工作区生效，不自动暂存、提交或推送。</p>
    <label>只读路径 · 每行一个
      <textarea className="pi-rpc-input" rows={3} value={readOnly} onChange={e => setReadOnly(e.target.value)}
        placeholder={'config/production\n/opt/ml/code/shared'}/>
    </label>
    <p>相对路径以各工作树为准。绝对路径按实际位置匹配，不能扩大工作区访问范围。禁止读写规则优先。</p>
    </> : <p role="status">重启 Jupyter Server 后可配置只读路径与独立审批代理。</p>}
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

export function SafetyPanel({state, act, models}: Props & {models: PiModelInfo[]}) {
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
      {(state.policy.reviewer ? ['策略','审批代理','检查点','审计'] : ['策略','检查点','审计']).map(t => <button key={t} aria-pressed={t===tab} onClick={() => select(t)}>{t}</button>)}
    </div>
    {tab==='审批代理' ? <ReviewerForm key={JSON.stringify(state.policy.reviewer)} state={state} act={act} models={models}/> :
      tab==='策略' ? <PolicyForm key={JSON.stringify(state.policy)} state={state} act={act}/> :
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

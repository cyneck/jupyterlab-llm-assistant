import React, { useState } from 'react';
import {
  PiModelInfo,
  PiSessionInfo,
  PiSessionStats
} from './api';

export interface SessionWorkspaceProps {
  sessions: PiSessionInfo[];
  activeSessionFile: string | null;
  busy: boolean;
  models: PiModelInfo[];
  currentModel: string;
  thinkingLevel: string;
  thinkingLevels: string[];
  stats: PiSessionStats | null;
  onRefresh: () => void;
  onNew: () => void;
  onSwitch: (sessionFile: string) => void;
  onRename: (sessionFile: string, currentName: string) => void;
  onDelete: (sessionFile: string) => void;
  onExport: () => void;
  onSelectModel: (model: PiModelInfo) => void;
  onSelectThinking: (level: string) => void;
  onCompact: () => void;
}

function formatTime(timestamp: string): string {
  if (!timestamp) {
    return '';
  }
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return '';
  }
  return date.toLocaleString(undefined, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  });
}

const LEVEL_NAMES: Record<string, string> = { off: '关闭', minimal: '极低', low: '低', medium: '中', high: '高', xhigh: '极高', max: '最高' };

export const SessionWorkspace: React.FC<SessionWorkspaceProps> = props => {
  const [query, setQuery] = useState('');
  const matches = props.sessions.filter(s =>
    [s.name, s.title].join(' ').toLowerCase().includes(query.trim().toLowerCase())
  );
  return (
    <div className="pi-history">
      <input type="search" placeholder="搜索会话" aria-label="搜索会话"
        value={query} onChange={e => setQuery(e.target.value)} />
      <div className="pi-history-head">会话 · {matches.length}
        <button onClick={props.onRefresh} title="刷新历史">↻</button>
        <button onClick={props.onNew} disabled={props.busy} title="新建会话">＋</button>
      </div>
      {!matches.length && <p>{query ? '没有匹配的会话' : '发送消息后，会话会自动保存在这里。'}</p>}
      {matches.map(s => {
        const active = props.activeSessionFile === s.sessionFile;
        return <div key={s.sessionFile} className="pi-history-row" aria-current={active}>
          <button className="pi-history-title" disabled={props.busy || active}
            onClick={() => props.onSwitch(s.sessionFile)} title={s.name || s.title}>
            <strong>{s.name || s.title || '未命名会话'}</strong>
            <small>{active && '当前 · '}{formatTime(s.timestamp)} · {s.messageCount} 条</small>
          </button>
          <details>
            <summary title="管理会话">•••</summary>
            {active && <>
              <button disabled={props.busy} onClick={() => props.onRename(s.sessionFile, s.name)}>重命名</button>
              <button onClick={props.onExport}>导出 HTML</button>
            </>}
            <button className="pi-rpc-danger" disabled={props.busy} onClick={() => props.onDelete(s.sessionFile)}>删除</button>
          </details>
        </div>;
      })}
    </div>
  );
};

export const SessionControls: React.FC<SessionWorkspaceProps> = props => {
  const percent = props.stats?.contextUsage?.percent;
  const cost = props.stats?.cost;
  const contextText =
    percent !== undefined && percent !== null
      ? `上下文 ${percent.toFixed(1)}%`
      : '上下文 —';
  const costText =
    typeof cost === 'number' && cost > 0 ? ` · 成本 $${cost.toFixed(4)}` : '';

  return (
    <div className="pi-session-controls">
        <select
          className="pi-rpc-select"
          value={props.currentModel}
          onChange={e => {
            const model = props.models.find(item => item.provider + '/' + item.id === e.target.value);
            if (model) {
              props.onSelectModel(model);
            }
          }}
          title="选择模型"
        >
          {props.models.length === 0 && <option value="">未配置模型</option>}
          {props.models.map(model => (
            <option key={`${model.provider || ''}:${model.id}`} value={model.provider + '/' + model.id}>
              {model.provider ? `${model.provider} / ` : ''}
              {model.name || model.id}
            </option>
          ))}
        </select>
        <select
          className="pi-rpc-select pi-rpc-select-sm"
          value={props.thinkingLevel}
          onChange={e => props.onSelectThinking(e.target.value)}
          disabled={props.busy || props.thinkingLevels.length < 2}
          aria-label="思考级别"
          title={props.thinkingLevels.length < 2 ? '当前模型不可调节，请检查配置中的模型思考能力' : '请求的思考级别，实际效果取决于模型和服务商'}
        >
          {!props.thinkingLevels.length && <option value={props.thinkingLevel}>思考 · 未知</option>}
          {props.thinkingLevels.map(level => (
            <option key={level} value={level}>
              思考 · {level === 'off' && props.currentModel.startsWith('ollama/') && props.thinkingLevels.length > 1 ? '模型默认' : LEVEL_NAMES[level] || level}
            </option>
          ))}
        </select>
        <span className="pi-rpc-session-sub">{contextText}{costText}</span>
        <button disabled={props.busy || !props.activeSessionFile} title="压缩当前会话上下文" onClick={props.onCompact}>压缩</button>
    </div>
  );
};

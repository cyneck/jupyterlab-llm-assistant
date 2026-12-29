/**
 * Compact session workspace for the pi RPC sidebar:
 * session list, branching, model selection and context stats.
 */

import React, { useState } from 'react';
import {
  PiForkMessage,
  PiModelInfo,
  PiSessionInfo,
  PiSessionStats
} from './api';

export interface SessionWorkspaceProps {
  sessions: PiSessionInfo[];
  activeSessionFile: string | null;
  forkMessages: PiForkMessage[];
  models: PiModelInfo[];
  currentModel: string;
  thinkingLevel: string;
  stats: PiSessionStats | null;
  onRefresh: () => void;
  onNew: () => void;
  onSwitch: (sessionFile: string) => void;
  onRename: (sessionFile: string, currentName: string) => void;
  onDelete: (sessionFile: string) => void;
  onExport: () => void;
  onFork: (entryId: string) => void;
  onClone: () => void;
  onLoadForks: () => void;
  onSelectModel: (model: PiModelInfo) => void;
  onSelectThinking: (level: string) => void;
  onCompact: () => void;
  onConfigure?: () => void;
  variant?: 'compact' | 'sidebar';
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

const THINKING_LEVELS = ['off', 'minimal', 'low', 'medium', 'high', 'xhigh'];

export const SessionWorkspace: React.FC<SessionWorkspaceProps> = props => {
  const sidebar = props.variant === 'sidebar';
  const [showSessions, setShowSessions] = useState(sidebar);
  const [showForks, setShowForks] = useState(false);

  const percent = props.stats?.contextUsage?.percent;
  const cost = props.stats?.cost;
  const contextText =
    percent !== undefined && percent !== null
      ? `上下文 ${percent.toFixed(1)}%`
      : '上下文 —';
  const costText =
    typeof cost === 'number' && cost > 0 ? ` · 成本 $${cost.toFixed(4)}` : '';

  return (
    <div className={`pi-rpc-workspace${sidebar ? ' pi-rpc-workspace-sidebar' : ''}`}>
      <div className="pi-rpc-workspace-row">
        <button
          className="pi-rpc-link"
          onClick={() => setShowSessions(!showSessions)}
          title="会话工作区"
        >
          {showSessions ? '▾' : '▸'} 会话 ({props.sessions.length})
        </button>
        <div className="pi-rpc-inline-actions">
          {!sidebar && <button className="pi-rpc-link" onClick={props.onNew} title="新建独立会话">
            新建
          </button>}
          <button className="pi-rpc-link" onClick={props.onRefresh} title="刷新会话与统计">
            刷新
          </button>
        </div>
      </div>

      {showSessions && (
        <div className="pi-rpc-session-list">
          {props.sessions.length === 0 && (
            <div className="pi-rpc-hint">发送消息后，会话将保存在这里。</div>
          )}
          {props.sessions.map(session => {
            const active =
              !!props.activeSessionFile &&
              props.activeSessionFile === session.sessionFile;
            return (
              <div
                key={session.sessionFile}
                className={`pi-rpc-session ${active ? 'pi-rpc-session-active' : ''}`}
              >
                <button className="pi-rpc-session-main" title={session.title}
                  aria-current={active} onClick={() => !active && props.onSwitch(session.sessionFile)}>
                  {session.name || session.title}
                </button>
                <div className="pi-rpc-session-sub">
                  {formatTime(session.timestamp)} · {session.messageCount} 条
                  {session.branchCount > 0 ? ` · ${session.branchCount} 分支` : ''}
                </div>
                <div className="pi-rpc-inline-actions">
                  <button
                    className="pi-rpc-link"
                    onClick={() => props.onRename(session.sessionFile, session.name)}
                  >
                    重命名
                  </button>
                  {active && <button className="pi-rpc-link" onClick={props.onExport} title="导出当前会话 HTML">
                    导出
                  </button>}
                  <button
                    className="pi-rpc-link pi-rpc-danger"
                    onClick={() => props.onDelete(session.sessionFile)}
                  >
                    删除
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="pi-rpc-workspace-row">
        <button
          className="pi-rpc-link"
          onClick={() => {
            if (!showForks) {
              props.onLoadForks();
            }
            setShowForks(!showForks);
          }}
          title="从历史消息创建分支"
        >
          {showForks ? '▾' : '▸'} 分支
        </button>
        <div className="pi-rpc-inline-actions">
          <button className="pi-rpc-link" onClick={props.onClone} title="复制当前分支为新会话">
            复制分支
          </button>
          <button className="pi-rpc-link" onClick={props.onCompact} title="压缩上下文">
            压缩
          </button>
        </div>
      </div>

      {showForks && (
        <div className="pi-rpc-fork-list">
          {props.forkMessages.length === 0 && (
            <div className="pi-rpc-hint">当前会话暂无可分支的用户消息。</div>
          )}
          {props.forkMessages.map(item => (
            <div key={item.entryId} className="pi-rpc-fork-item">
              <span title={item.text}>{item.text.slice(0, 80)}</span>
              <button className="pi-rpc-link" onClick={() => props.onFork(item.entryId)}>
                从此分支
              </button>
            </div>
          ))}
        </div>
      )}

      {sidebar && <strong className="pi-model-title">模型与思考级别
        <button className="pi-rpc-link" onClick={props.onConfigure}>配置模型</button>
      </strong>}
      <div className="pi-rpc-workspace-row">
        <select
          className="pi-rpc-select"
          value={props.currentModel}
          onChange={e => {
            const model = props.models.find(item => item.id === e.target.value);
            if (model) {
              props.onSelectModel(model);
            }
          }}
          title="选择模型"
        >
          {props.models.length === 0 && <option value="">未配置模型</option>}
          {props.models.map(model => (
            <option key={`${model.provider || ''}:${model.id}`} value={model.id}>
              {model.provider ? `${model.provider} / ` : ''}
              {model.name || model.id}
            </option>
          ))}
        </select>
        <select
          className="pi-rpc-select pi-rpc-select-sm"
          value={props.thinkingLevel}
          onChange={e => props.onSelectThinking(e.target.value)}
          title="思考级别"
        >
          {THINKING_LEVELS.map(level => (
            <option key={level} value={level}>
              {level}
            </option>
          ))}
        </select>
      </div>
      <div className="pi-rpc-session-sub">
        {contextText}
        {costText}
      </div>
    </div>
  );
};

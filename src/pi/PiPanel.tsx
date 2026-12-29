/**
 * Sidebar React panel for the pi coding agent (JSONL RPC over SSE).
 * M2a: session workspace, branching, model/context controls and extension UI.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ReactWidget } from '@jupyterlab/apputils';
import { Panel } from '@lumino/widgets';
import {
  PiAssistantEvent,
  PiExtensionUiRequest,
  PiForkMessage,
  PiModelInfo,
  PiRpcApi,
  PiSessionInfo,
  PiSessionStats,
  PiStatus
} from './api';
import { FileGitPanel } from './FileGitPanel';
import { ModelConfigPanel } from './ModelConfigPanel';
import { SessionWorkspace, SessionWorkspaceProps } from './SessionWorkspace';

interface ToolEntry {
  id: string;
  name: string;
  status: 'running' | 'done' | 'error';
  detail: string;
}

interface ChatItem {
  id: string;
  role: 'user' | 'assistant' | 'system';
  text: string;
  tools: ToolEntry[];
}

type SendMode = 'prompt' | 'steer' | 'follow_up';

function summarize(value: unknown): string {
  if (value === undefined || value === null) {
    return '';
  }
  let text = '';
  if (typeof value === 'string') {
    text = value;
  } else if (typeof value === 'object' && 'content' in (value as Record<string, unknown>)) {
    const content = (value as Record<string, unknown>).content;
    if (Array.isArray(content)) {
      text = content
        .map(block => {
          const b = block as Record<string, unknown>;
          return typeof b.text === 'string' ? b.text : '';
        })
        .join('\n');
    }
  } else {
    text = JSON.stringify(value);
  }
  return text.length > 600 ? `${text.slice(0, 600)}…` : text;
}

function extractAssistantText(message: unknown): string | null {
  if (!message || typeof message !== 'object') {
    return null;
  }
  const content = (message as Record<string, unknown>).content;
  if (!Array.isArray(content)) {
    return null;
  }
  return content
    .map(block => {
      const b = block as Record<string, unknown>;
      return b.type === 'text' && typeof b.text === 'string' ? b.text : '';
    })
    .join('');
}

function messagesToItems(messages: unknown[]): ChatItem[] {
  const result: ChatItem[] = [];
  messages.forEach((raw, index) => {
    const message = raw as Record<string, unknown> | undefined;
    if (!message || typeof message !== 'object') {
      return;
    }
    const role = message.role;
    if (role !== 'user' && role !== 'assistant') {
      return;
    }
    const content = message.content;
    const text = Array.isArray(content)
      ? content
          .map(block => {
            const b = block as Record<string, unknown>;
            if (b.type === 'text' && typeof b.text === 'string') {
              return b.text;
            }
            if (b.type === 'toolCall' && typeof b.name === 'string') {
              return `\n[工具调用: ${b.name}]`;
            }
            return '';
          })
          .join('')
      : typeof content === 'string'
      ? content
      : '';
    if (text.trim()) {
      result.push({
        id: `hist-${index}`,
        role,
        text,
        tools: []
      });
    }
  });
  return result;
}

export class PiRpcPanel extends Panel {
  constructor() {
    super();
    this.addClass('pi-rpc-panel');
    this.addWidget(ReactWidget.create(<PiRpcChat />));
  }
}

export interface PiRpcChatProps {
  layout?: 'compact' | 'full';
}

export const PiRpcChat: React.FC<PiRpcChatProps> = ({ layout = 'compact' }) => {
  const apiRef = useRef<PiRpcApi>(new PiRpcApi());
  const counterRef = useRef(0);
  const [items, setItems] = useState<ChatItem[]>([]);
  const [input, setInput] = useState('');
  const [sendMode, setSendMode] = useState<SendMode>('prompt');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<PiStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sessions, setSessions] = useState<PiSessionInfo[]>([]);
  const [activeSessionFile, setActiveSessionFile] = useState<string | null>(null);
  const [forkMessages, setForkMessages] = useState<PiForkMessage[]>([]);
  const [models, setModels] = useState<PiModelInfo[]>([]);
  const [currentModel, setCurrentModel] = useState('');
  const [thinkingLevel, setThinkingLevel] = useState('off');
  const [stats, setStats] = useState<PiSessionStats | null>(null);
  const [dialog, setDialog] = useState<PiExtensionUiRequest | null>(null);
  const [showConfig, setShowConfig] = useState(false);
  const [showFiles, setShowFiles] = useState(false);
  const [rightTab, setRightTab] = useState<'files' | 'config' | null>(null);
  const [left, setLeft] = useState(true);
  const [narrow, setNarrow] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!root.current) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width) setNarrow(entry.contentRect.width < 960);
    });
    observer.observe(root.current);
    return () => observer.disconnect();
  }, [layout]);
  useEffect(() => setLeft(!narrow), [narrow]);
  const [dialogValue, setDialogValue] = useState('');
  const listRef = useRef<HTMLDivElement>(null);
  const followOutput = useRef(true);

  const nextId = useCallback(() => `pi-${++counterRef.current}`, []);

  const appendSystem = useCallback(
    (text: string) => {
      setItems(prev => [...prev, { id: nextId(), role: 'system', text, tools: [] }]);
    },
    [nextId]
  );

  const ensureAssistant = useCallback(
    (updater: (item: ChatItem) => ChatItem) => {
      setItems(prev => {
        const last = prev[prev.length - 1];
        if (last && last.role === 'assistant') {
          return [...prev.slice(0, -1), updater(last)];
        }
        const created: ChatItem = { id: nextId(), role: 'assistant', text: '', tools: [] };
        return [...prev, updater(created)];
      });
    },
    [nextId]
  );

  const loadMessages = useCallback(async () => {
    try {
      const data = await apiRef.current.command<{ messages?: unknown[] }>({
        type: 'get_messages'
      });
      if (Array.isArray(data.messages)) {
        setItems(messagesToItems(data.messages));
      } else {
        setItems([]);
      }
    } catch (err) {
      setItems([]);
    }
  }, []);

  const refreshAll = useCallback(async () => {
    const api = apiRef.current;
    const results = await Promise.allSettled([
      api.status(),
      api.sessions(),
      api.command<{ model?: PiModelInfo; thinkingLevel?: string }>({ type: 'get_state' }),
      api.command<{ models?: PiModelInfo[] }>({ type: 'get_available_models' }),
      api.command<PiSessionStats>({ type: 'get_session_stats' })
    ]);
    if (results[0].status === 'fulfilled') {
      setStatus(results[0].value);
    }
    if (results[1].status === 'fulfilled') {
      setSessions(results[1].value.sessions || []);
      setActiveSessionFile(results[1].value.activeSessionFile);
    }
    if (results[2].status === 'fulfilled') {
      setCurrentModel(results[2].value.model?.id || '');
      setThinkingLevel(results[2].value.thinkingLevel || 'off');
    }
    if (results[3].status === 'fulfilled') {
      setModels(results[3].value.models || []);
    }
    if (results[4].status === 'fulfilled') {
      setStats(results[4].value);
    }
  }, []);

  const runCommand = useCallback(
    async (payload: Record<string, unknown>, after?: () => Promise<void> | void) => {
      try {
        setError(null);
        await apiRef.current.command(payload);
        if (after) {
          await after();
        }
        await refreshAll();
      } catch (err) {
        setError(String(err));
      }
    },
    [refreshAll]
  );

  const handleEvent = useCallback(
    (event: PiAssistantEvent) => {
      const sub = event.assistantMessageEvent;
      if (event.type === 'message_update' && sub?.type === 'text_delta' && sub.delta) {
        const delta = sub.delta;
        ensureAssistant(item => ({ ...item, text: item.text + delta }));
        return;
      }
      if (event.type === 'message_end') {
        const text = extractAssistantText(event.message);
        if (text !== null) {
          ensureAssistant(item => ({ ...item, text }));
        }
        return;
      }
      if (event.type === 'tool_execution_start') {
        const id = event.toolCallId || nextId();
        const name = event.toolName || 'tool';
        const detail = summarize(event.args);
        ensureAssistant(item => ({
          ...item,
          tools: [...item.tools, { id, name, status: 'running', detail }]
        }));
        return;
      }
      if (event.type === 'tool_execution_update') {
        const id = event.toolCallId;
        if (!id) {
          return;
        }
        const detail = summarize(event.partialResult);
        ensureAssistant(item => ({
          ...item,
          tools: item.tools.map(tool =>
            tool.id === id ? { ...tool, detail: detail || tool.detail } : tool
          )
        }));
        return;
      }
      if (event.type === 'tool_execution_end') {
        const id = event.toolCallId;
        if (!id) {
          return;
        }
        const detail = summarize(event.result);
        ensureAssistant(item => ({
          ...item,
          tools: item.tools.map(tool =>
            tool.id === id
              ? {
                  ...tool,
                  status: event.isError ? 'error' : 'done',
                  detail: detail || tool.detail
                }
              : tool
          )
        }));
        return;
      }
      if (event.type === 'extension_ui_request') {
        const method = String(event.method || '');
        if (['select', 'confirm', 'input', 'editor'].includes(method)) {
          setDialog(event as unknown as PiExtensionUiRequest);
          setDialogValue(String(event.prefill || ''));
        } else if (method === 'notify' || method === 'setStatus' || method === 'setWidget') {
          const text = summarize(event.message ?? event.value ?? event.data);
          if (text) {
            appendSystem(`[${method}] ${text}`);
          }
        }
        return;
      }
      if (event.type === 'agent_settled' || event.type === 'pi_rpc_process_exit') {
        setBusy(false);
        void refreshAll();
        if (event.type === 'pi_rpc_process_exit') {
          appendSystem('pi 进程已退出，发送下一条消息时将自动重启。');
        }
        return;
      }
      if (event.type === 'response' && event.command === 'prompt') {
        if (event.success === false) {
          setBusy(false);
          setError(event.error || 'pi RPC command failed');
        } else {
          // Per pi RPC docs, "handled" means no run started and no
          // agent_settled event will follow.
          const data = event.data as Record<string, unknown> | undefined;
          if (data?.disposition === 'handled') {
            setBusy(false);
            void refreshAll();
          }
        }
      }
    },
    [appendSystem, ensureAssistant, nextId, refreshAll]
  );

  useEffect(() => {
    let mounted = true;
    const source = apiRef.current.subscribe(handleEvent);
    void refreshAll().then(() => {
      if (mounted) {
        void loadMessages();
      }
    });
    return () => {
      mounted = false;
      source.close();
    };
  }, [handleEvent, loadMessages, refreshAll]);

  useEffect(() => {
    if (listRef.current && followOutput.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [items]);

  useEffect(() => {
    followOutput.current = true;
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [activeSessionFile]);

  const send = useCallback(async () => {
    const message = input.trim();
    if (!message || (busy && sendMode === 'prompt')) {
      return;
    }
    setError(null);
    followOutput.current = true;
    setInput('');
    setBusy(true);
    if (sendMode === 'prompt') {
      setItems(prev => [...prev, { id: nextId(), role: 'user', text: message, tools: [] }]);
    }
    try {
      await apiRef.current.command({ type: sendMode, message });
      if (sendMode !== 'prompt') {
        setSendMode('prompt');
      }
    } catch (err) {
      setBusy(false);
      setError(String(err));
    }
  }, [busy, input, nextId, sendMode]);

  const abort = useCallback(async () => {
    await runCommand({ type: 'abort' });
  }, [runCommand]);

  const answerDialog = useCallback(
    async (payload: Record<string, unknown>) => {
      try {
        await apiRef.current.extensionUiResponse({ id: dialog?.id || '', ...payload });
      } catch (err) {
        setError(String(err));
      } finally {
        setDialog(null);
        setDialogValue('');
      }
    },
    [dialog]
  );

  const onNew = useCallback(() => {
    void runCommand({ type: 'new_session' }, loadMessages);
  }, [loadMessages, runCommand]);

  const onSwitch = useCallback(
    (sessionFile: string) => {
      void runCommand({ type: 'switch_session', sessionPath: sessionFile }, loadMessages);
    },
    [loadMessages, runCommand]
  );

  const onRename = useCallback(
    (sessionFile: string, currentName: string) => {
      const name = window.prompt('会话名称', currentName);
      if (!name || !name.trim()) {
        return;
      }
      if (activeSessionFile && sessionFile === activeSessionFile) {
        void runCommand({ type: 'set_session_name', name: name.trim() });
      } else {
        void runCommand(
          { type: 'switch_session', sessionPath: sessionFile },
          async () => {
            await apiRef.current.command({ type: 'set_session_name', name: name.trim() });
            await loadMessages();
          }
        );
      }
    },
    [activeSessionFile, loadMessages, runCommand]
  );

  const onDelete = useCallback(
    (sessionFile: string) => {
      if (!window.confirm('删除该会话文件？此操作不可撤销。')) {
        return;
      }
      void (async () => {
        try {
          setError(null);
          await apiRef.current.deleteSession(sessionFile);
          if (activeSessionFile === sessionFile) {
            await loadMessages();
          }
          await refreshAll();
        } catch (err) {
          setError(String(err));
        }
      })();
    },
    [activeSessionFile, loadMessages, refreshAll]
  );

  const onExport = useCallback(() => {
    void (async () => {
      try {
        const data = await apiRef.current.command<{ path?: string }>({ type: 'export_html' });
        appendSystem(`已导出 HTML：${data.path || '（路径未返回）'}`);
      } catch (err) {
        setError(String(err));
      }
    })();
  }, [appendSystem]);

  const onFork = useCallback(
    (entryId: string) => {
      void runCommand({ type: 'fork', entryId }, loadMessages);
    },
    [loadMessages, runCommand]
  );

  const onClone = useCallback(() => {
    void runCommand({ type: 'clone' }, loadMessages);
  }, [loadMessages, runCommand]);

  const onLoadForks = useCallback(() => {
    void (async () => {
      try {
        const data = await apiRef.current.command<{ messages?: PiForkMessage[] }>({
          type: 'get_fork_messages'
        });
        setForkMessages(data.messages || []);
      } catch (err) {
        setError(String(err));
      }
    })();
  }, []);

  const onCompact = useCallback(() => {
    void runCommand({ type: 'compact' }, loadMessages);
  }, [loadMessages, runCommand]);

  const onSelectModel = useCallback(
    (model: PiModelInfo) => {
      void runCommand({
        type: 'set_model',
        provider: model.provider,
        modelId: model.id
      });
    },
    [runCommand]
  );

  const onSelectThinking = useCallback(
    (level: string) => {
      void runCommand({ type: 'set_thinking_level', level });
    },
    [runCommand]
  );

  const onConfigApplied = useCallback(async () => {
    await refreshAll();
    await loadMessages();
  }, [loadMessages, refreshAll]);

  const sessionProps: SessionWorkspaceProps = {
    sessions,
    activeSessionFile,
    forkMessages,
    models,
    currentModel,
    thinkingLevel,
    stats,
    onRefresh: () => void refreshAll(),
    onNew,
    onSwitch,
    onRename,
    onDelete,
    onExport,
    onFork,
    onClone,
    onLoadForks,
    onSelectModel,
    onSelectThinking,
    onCompact
  };

  const insertPath = (path: string) => {
    setInput(prev => `${prev}${prev && !prev.endsWith(' ') ? ' ' : ''}@${path} `);

    if (narrow) setRightTab(null);
    editor.current?.focus();
  };

  const stream = <MessageStream items={items} listRef={listRef} onScroll={({ currentTarget }) => {
    const { scrollHeight, clientHeight, scrollTop } = currentTarget;
    followOutput.current = scrollHeight - clientHeight - scrollTop < 64;
  }} />;
  const composer = (
    <Composer
      editor={editor}
      input={input}
      setInput={setInput}
      send={send}
      sendMode={sendMode}
      setSendMode={setSendMode}
      busy={busy}
      abort={abort}
    />
  );
  const dialogNode = dialog ? (
    <DialogOverlay
      dialog={dialog}
      dialogValue={dialogValue}
      setDialogValue={setDialogValue}
      answerDialog={answerDialog}
    />
  ) : null;

  if (layout === 'full') {
    const toggle = (tab: 'files' | 'config') => {
      if (narrow) setLeft(false);
      setRightTab(rightTab === tab ? null : tab);
    };
    const dismiss = () => {
      setRightTab(null);
      if (narrow) setLeft(false);
    };
    const empty = !items.length && !busy;
    return (
      <div className="pi-app-root" ref={root} onKeyDown={e => {
        if (e.key === 'Escape' && !dialog) dismiss();
      }}>
        <header className="pi-app-header">
          <button title="会话列表" aria-expanded={left} onClick={() => {
            if (narrow) setRightTab(null);
            setLeft(!left);
          }}><Icon name="panel" /></button>
          <strong>Pi Coding Agent</strong>
          <span className="pi-path" title={status?.cwd}>
            {status ? status.available ? status.cwd.split(/[\\/]/).filter(Boolean).pop() || status.cwd : '未检测到 Pi' : '连接中…'}
          </span>
          <button title="新建会话" onClick={onNew}><Icon name="plus" /><span>新建会话</span></button>
          <button title="文件与 Git" aria-expanded={rightTab === 'files'} onClick={() => toggle('files')}>
            <Icon name="folder" /><span>文件 / Git</span>
          </button>
          <button title="配置中心" aria-expanded={rightTab === 'config'} onClick={() => toggle('config')}>
            <Icon name="settings" />
          </button>
        </header>
        <div className="pi-app-body">
          {narrow && (left || rightTab) && <button className="pi-shade" aria-label="关闭面板" onClick={dismiss} />}
          <aside className="pi-app-left" hidden={!left}>
            <SessionWorkspace {...sessionProps} variant="sidebar" onConfigure={() => {
              if (narrow) setLeft(false);
              setRightTab('config');
            }} onSwitch={file => {
              if (narrow) setLeft(false);
              onSwitch(file);
            }} />
          </aside>
          <main className={empty ? 'pi-app-center pi-start' : 'pi-app-center'}>
            {error && <div role="alert" className="pi-rpc-error">{error}</div>}
            {empty ? (
              <div className="pi-welcome">
                <span aria-hidden="true">π</span>
                <h2>今天想做点什么？</h2>
                <p>描述你的任务，或从文件面板引用项目文件。</p>
              </div>
            ) : stream}
            {busy && <div className="pi-running" role="status">Pi 正在处理…</div>}
            {composer}
            {empty && <div className="pi-starters">
              {starters.map(({ icon, label, prompt }) => (
                <button key={label} title={prompt} onClick={() => {
                  setInput(prev => prev ? prev + '\n' + prompt : prompt);
                  editor.current?.focus();
                }}><Icon name={icon} />{label}</button>
              ))}
            </div>}
          </main>
          {rightTab && <aside className="pi-app-right">
            <div className="pi-app-tabs">
              <strong>{rightTab === 'files' ? '文件 / Git' : '配置中心'}</strong>
              <button title="关闭面板" onClick={dismiss}><Icon name="close" /></button>
            </div>
            <div className="pi-app-tab-content">
              {rightTab === 'files' ? (
                <FileGitPanel
                  api={apiRef.current}
                  cwd={status?.cwd || ''}
                  onInsertPath={insertPath}
                  onApplied={onConfigApplied}
                  onClose={dismiss}
                  embedded
                />
              ) : (
                <ModelConfigPanel
                  api={apiRef.current}
                  onApplied={onConfigApplied}
                  onClose={dismiss}
                  embedded
                />
              )}
            </div>
          </aside>}
        </div>
        {dialogNode}
      </div>
    );
  }

  if (showConfig) {
    return (
      <div className="pi-rpc-root">
        <ModelConfigPanel
          api={apiRef.current}
          onApplied={onConfigApplied}
          onClose={() => setShowConfig(false)}
        />
      </div>
    );
  }

  if (showFiles) {
    return (
      <div className="pi-rpc-root">
        <FileGitPanel
          api={apiRef.current}
          cwd={status?.cwd || ''}
          onInsertPath={insertPath}
          onApplied={onConfigApplied}
          onClose={() => setShowFiles(false)}
        />
      </div>
    );
  }

  return (
    <div className="pi-rpc-root">
      <div className="pi-rpc-header">
        <span className="pi-rpc-title">Pi Coding Agent</span>
        <div className="pi-rpc-inline-actions">
          <button
            className="pi-rpc-link"
            onClick={() => setShowFiles(true)}
            title="浏览文件、查看 Git diff 与管理 worktree"
          >
            文件/Git
          </button>
          <button
            className="pi-rpc-link"
            onClick={() => setShowConfig(true)}
            title="配置模型凭据、Skills、MCP 与插件"
          >
            配置
          </button>
          <button className="pi-rpc-button" onClick={onNew} title="新建独立会话">
            新建
          </button>
        </div>
      </div>
      <div className="pi-rpc-meta">
        {status ? (
          status.available ? (
            <span>cwd: {status.cwd}</span>
          ) : (
            <span className="pi-rpc-warning">
              未检测到 pi 命令（需 Node.js ≥ 22.19 + @earendil-works/pi-coding-agent）
            </span>
          )
        ) : (
          <span>连接中…</span>
        )}
      </div>
      <SessionWorkspace {...sessionProps} />
      {error && <div className="pi-rpc-error">{error}</div>}
      {stream}
      {composer}
      {dialogNode}
    </div>
  );
};

const MessageStream: React.FC<{
  items: ChatItem[];
  listRef: React.RefObject<HTMLDivElement>;
  onScroll: React.UIEventHandler<HTMLDivElement>;
}> = ({ items, listRef, onScroll }) => (
  <div className="pi-rpc-messages" ref={listRef} onScroll={onScroll}>
    {items.length === 0 && (
      <div className="pi-rpc-empty">
        输入任务，让 pi 在 notebook 工作目录中读取、修改文件并执行命令。
      </div>
    )}
    {items.map(item => (
      <div key={item.id} className={`pi-rpc-message pi-rpc-${item.role}`}>
        {item.text && <div className="pi-rpc-text">{item.text}</div>}
        {item.tools.map(tool => (
          <div key={tool.id} className={`pi-rpc-tool pi-rpc-tool-${tool.status}`}>
            <strong>{tool.name}</strong>
            {tool.detail && <pre>{tool.detail}</pre>}
          </div>
        ))}
      </div>
    ))}
  </div>
);

const icons = {
  panel: 'M3 4h18v16H3z M9 4v16',
  plus: 'M12 5v14M5 12h14',
  close: 'M6 6l12 12M6 18L18 6',
  folder: 'M3 6a1 1 0 0 1 1-1h6l2 3h8a1 1 0 0 1 1 1v10H3z',
  settings: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 5h4v4H7zM13 15h4v4h-4z',
  send: 'M12 20V4M5 11l7-7 7 7',
  code: 'M7 7l-5 5 5 5M17 7l5 5-5 5M14 4l-4 16',
  chart: 'M4 4v16h17M9 15v-4m5 4V5m5 10V8',
  git: 'M6 8v8m0 0a3 3 0 1 0 0 6 3 3 0 1 0 0-6M6 8a3 3 0 1 0 0-6 3 3 0 1 0 0 6M6 16c0-5 12 0 12-8m0 0a3 3 0 1 0 0-6 3 3 0 1 0 0 6'
};

const Icon = ({ name }: { name: keyof typeof icons }) => (
  <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    <path d={icons[name]} />
  </svg>
);

const starters = [
  { icon: 'code', label: '了解项目', prompt: '请梳理当前项目的目录结构，说明主要模块和运行入口。' },
  { icon: 'chart', label: '探索数据', prompt: '请找出工作目录中的数据文件，概述字段、数据分布和缺失情况。' },
  { icon: 'git', label: '审查改动', prompt: '请检查当前 Git 改动，指出潜在问题和需要补充的测试。' }
] as const;

interface ComposerProps {
  editor: React.RefObject<HTMLTextAreaElement>;
  input: string;
  setInput: React.Dispatch<React.SetStateAction<string>>;
  send: () => Promise<void>;
  sendMode: SendMode;
  setSendMode: React.Dispatch<React.SetStateAction<SendMode>>;
  busy: boolean;
  abort: () => Promise<void>;
}

const Composer: React.FC<ComposerProps> = ({
  editor,
  input,
  setInput,
  send,
  sendMode,
  setSendMode,
  busy,
  abort
}) => (
  <div className="pi-rpc-composer">
    <textarea
      ref={editor}
      aria-label="任务描述"
      value={input}
      onChange={e => setInput(e.target.value)}
      onKeyDown={e => {
        if (!e.nativeEvent.isComposing && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          void send();
        }
      }}
      placeholder="描述任务，或粘贴代码…"
      rows={3}
    />
    <div className="pi-rpc-actions">
      <select
        className="pi-rpc-select pi-rpc-select-sm"
        value={sendMode}
        onChange={e => setSendMode(e.target.value as SendMode)}
        title="发送方式：prompt 新建回合；steer 运行中插入；follow_up 完成后追加"
      >
        <option value="prompt">普通对话</option>
        <option value="steer">插入指令</option>
        <option value="follow_up">完成后追加</option>
      </select>
      <span className="pi-shortcut">Ctrl / ⌘ + Enter</span>
      {busy && <button className="pi-rpc-button" onClick={() => void abort()}>停止</button>}
      <button className="pi-rpc-button pi-rpc-primary"
        onClick={() => void send()}
        disabled={!input.trim() || (busy && sendMode === 'prompt')}
        title="发送 (Ctrl / ⌘ + Enter)" aria-label="发送">
        <Icon name="send" />
      </button>
    </div>
  </div>
);

interface DialogOverlayProps {
  dialog: PiExtensionUiRequest;
  dialogValue: string;
  setDialogValue: React.Dispatch<React.SetStateAction<string>>;
  answerDialog: (payload: Record<string, unknown>) => Promise<void>;
}

const DialogOverlay: React.FC<DialogOverlayProps> = ({
  dialog,
  dialogValue,
  setDialogValue,
  answerDialog
}) => (
  <div className="pi-rpc-dialog">
    <div className="pi-rpc-dialog-title">{dialog.title || 'pi 请求确认'}</div>
    {dialog.message && <div className="pi-rpc-dialog-body">{dialog.message}</div>}
    {dialog.method === 'select' && (
      <div className="pi-rpc-dialog-options">
        {(dialog.options || []).map(option => (
          <button
            key={option}
            className="pi-rpc-button"
            onClick={() => void answerDialog({ value: option })}
          >
            {option}
          </button>
        ))}
      </div>
    )}
    {(dialog.method === 'input' || dialog.method === 'editor') && (
      <textarea
        className="pi-rpc-dialog-input"
        rows={dialog.method === 'editor' ? 5 : 2}
        placeholder={dialog.placeholder || ''}
        value={dialogValue}
        onChange={e => setDialogValue(e.target.value)}
      />
    )}
    <div className="pi-rpc-dialog-actions">
      {dialog.method === 'confirm' && (
        <>
          <button
            className="pi-rpc-button pi-rpc-primary"
            onClick={() => void answerDialog({ confirmed: true })}
          >
            确认
          </button>
          <button
            className="pi-rpc-button"
            onClick={() => void answerDialog({ confirmed: false })}
          >
            拒绝
          </button>
        </>
      )}
      {(dialog.method === 'input' || dialog.method === 'editor') && (
        <button
          className="pi-rpc-button pi-rpc-primary"
          onClick={() => void answerDialog({ value: dialogValue })}
        >
          提交
        </button>
      )}
      <button
        className="pi-rpc-button"
        onClick={() => void answerDialog({ cancelled: true })}
      >
        取消
      </button>
    </div>
  </div>
);

export default PiRpcPanel;

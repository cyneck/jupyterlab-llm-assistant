/**
 * Sidebar React panel for the pi coding agent (JSONL RPC over SSE).
 * M2a: session workspace, branching, model/context controls and extension UI.
 */

import { MarkdownRenderer } from '../components/MarkdownRenderer';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ReactWidget } from '@jupyterlab/apputils';
import { Panel } from '@lumino/widgets';
import {
  PiAssistantEvent,
  PiExtensionUiRequest,
  PiModelInfo,
  PiRpcApi,
  PiSessionInfo,
  PiSessionStats,
  PiStatus, WorkState
} from './api';
import { Approvals, SafetyPanel, SafetyState } from './SafetyPanel';
import { SessionTree, TeamPanel } from './WorkPanel';
import { RightPane } from './RightPane';
import { FileGitPanel } from './FileGitPanel';
import { ModelConfigPanel } from './ModelConfigPanel';
import { Attachment, Composer, promptWithFiles } from './Composer';
import { SessionWorkspace, SessionWorkspaceProps } from './SessionWorkspace';

interface ToolEntry {
  id: string;
  name: string;
  status: 'running' | 'done' | 'error';
  detail: string;
  args?: string;
}

interface ChatItem {
  id: string;
  role: 'user' | 'assistant' | 'system';
  text: string;
  tools: ToolEntry[];
  thinking?: string;
  model?: string;
  tokens?: number;
  images?: Attachment[];
}



function metadata(message: Record<string, unknown>) {
  const usage = message.usage as { output?: number } | undefined;
  return { model: message.model as string | undefined, tokens: usage?.output };
}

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

function thinkingText(message: unknown): string {
  const blocks = (message as { content?: unknown })?.content;
  return Array.isArray(blocks) ? blocks.filter(b => b?.type === 'thinking' && !b.redacted)
    .map(b => typeof b.thinking === 'string' ? b.thinking : '').join('\n') : '';
}

function messagesToItems(messages: unknown[]): ChatItem[] {
  const calls = new Map<string, ToolEntry>();
  const result: ChatItem[] = [];
  messages.forEach((raw, index) => {
    const message = raw as Record<string, unknown> | undefined;
    if (!message || typeof message !== 'object') {
      return;
    }
    const role = message.role;
    if (role === 'toolResult') {
      const call = calls.get(String(message.toolCallId));
      if (call) {
        call.status = message.isError ? 'error' : 'done';
        call.detail += '\n' + summarize(message);
      }
      return;
    }
    const tools: ToolEntry[] = [];
    const thinking = thinkingText(message);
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
              const call: ToolEntry = { id: String(b.id || index + '-' + tools.length),
                name: b.name, status: 'done', detail: summarize(b.arguments) };
              tools.push(call);
              calls.set(call.id, call);
              return '';
            }
            return '';
          })
          .join('')
      : typeof content === 'string'
      ? content
      : '';
    const images: Attachment[] = Array.isArray(content) ? content
      .filter(b => b?.type === 'image' && /^image\/(png|jpeg|gif|webp)$/.test(b.mimeType))
      .map((image, i) => ({ name: '图片 ' + (i + 1), image })) : [];
    if (text.trim() || images.length || tools.length || thinking) {
      result.push({
        thinking, images, ...metadata(message),
        id: `hist-${index}`,
        role,
        text,
        tools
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
  const [files, setFiles] = useState<Attachment[]>([]);
  const [work, setWork] = useState<WorkState>({queue:[],teams:[],paused:false,error:'',handoff:''});
  const {queue, paused} = work;
  const [retry, setRetry] = useState('');
  const [tree, setTree] = useState(false);
  const refreshWork = useCallback(() => {
    void apiRef.current.work().then(setWork).catch(err => setError(String(err)));
  }, []);
  const [posting, setPosting] = useState(false);

  const [compacting, setCompacting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<PiStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sessions, setSessions] = useState<PiSessionInfo[]>([]);
  const [activeSessionFile, setActiveSessionFile] = useState<string | null>(null);
  const [models, setModels] = useState<PiModelInfo[]>([]);
  const [currentModel, setCurrentModel] = useState('');
  const [thinkingLevels, setThinkingLevels] = useState<string[]>([]);
  const refreshId = useRef(0);
  const lastModel = useRef('');
  const [thinkingLevel, setThinkingLevel] = useState('off');
  const [stats, setStats] = useState<PiSessionStats | null>(null);
  const [dialog, setDialog] = useState<PiExtensionUiRequest | null>(null);
  const [showConfig, setShowConfig] = useState(false);
  const [showFiles, setShowFiles] = useState(false);
  const [pane, setPane] = useState<'sessions' | 'files' | 'config' | 'team' | 'safety' | null>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true);
  const [rightTab, setRightTab] = useState<'files' | 'config'>('files');
  const [dialogValue, setDialogValue] = useState('');
  const listRef = useRef<HTMLDivElement>(null);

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
    const request = ++refreshId.current;
    const results = await Promise.allSettled([
      api.status(),
      api.sessions(),
      api.command<{ model?: PiModelInfo; thinkingLevel?: string }>({ type: 'get_state' }),
      api.command<{ models?: PiModelInfo[] }>({ type: 'get_available_models' }),
      api.command<PiSessionStats>({ type: 'get_session_stats' }),
      api.command<{ levels: string[] }>({ type: 'get_available_thinking_levels' })
    ]);
    if (request !== refreshId.current) return;
    if (results[0].status === 'fulfilled') {
      setStatus(results[0].value);
    }
    if (results[1].status === 'fulfilled') {
      setSessions(results[1].value.sessions || []);
      setActiveSessionFile(results[1].value.activeSessionFile);
    }
    if (results[2].status === 'fulfilled') {
      const model = results[2].value.model;
      const key = model ? model.provider + '/' + model.id : '';
      const level = results[2].value.thinkingLevel || 'off';
      const levels = results[5].status === 'fulfilled' ? results[5].value.levels || [] : [];
      setCurrentModel(key);
      setThinkingLevels(levels);
      setThinkingLevel(level);
      if (key && lastModel.current !== key && levels.length) {
        lastModel.current = key;
        let saved: string | null = null;
        try { saved = localStorage.getItem('pi.thinking.' + key); } catch { /* private browser */ }
        if (saved && saved !== level && levels.includes(saved)) {
          try {
            await api.command({type: 'set_thinking_level', level: saved});
            if (request !== refreshId.current) return;
            setThinkingLevel(saved);
          } catch (err) { setError(String(err)); }
        }
      }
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

  const [safety, setSafety] = useState<SafetyState>();
  const safetyRequest = useRef(0);
  const refreshSafety = useCallback(() => {
    const request = ++safetyRequest.current;
    void apiRef.current.safety().then(state => {
      if (request === safetyRequest.current) setSafety(state);
    }).catch(err => setError(String(err)));
  }, []);
  const protect = async (change: Record<string,unknown>) => {
    try {
      setError(null);
      await apiRef.current.safety(change);
      refreshSafety();
      if (change.action === 'resume') {
        await refreshAll();
        await loadMessages();
      }
    } catch (e) { setError(String(e)); refreshSafety(); }
  };

  const handleEvent = useCallback(
    (event: PiAssistantEvent) => {
      if (event.type === 'safety_tripped') {
        setError('任务已达到安全限制并停止，请打开安全面板查看审计记录。');
        return;
      }
      if (event.type === 'safety_changed') { refreshSafety(); return; }
      if (event.type === 'work_changed') { refreshWork(); return; }
      if (event.type === 'auto_retry_start') {
        setError(null);
        setRetry('重试 ' + event.attempt + '/' + event.maxAttempts + ' · 等待 ' + Number(event.delayMs) / 1000 + ' 秒');
        return;
      }
      if (['auto_retry_end','agent_settled','pi_rpc_process_exit'].includes(event.type)) setRetry('');
      const message = event.message as { role?: string; errorMessage?: string } | undefined;
      if (event.type === 'compaction_start' || event.type === 'auto_compaction_start') {
        setCompacting(true);
        return;
      }
      if (event.type === 'compaction_end' || event.type === 'auto_compaction_end') {
        setCompacting(false);
        if (event.errorMessage) setError(String(event.errorMessage));
        if (event.result) void loadMessages();
        void refreshAll();
        return;
      }
      if (event.type === 'message_start' && message?.role === 'assistant') {
        const item: ChatItem = { id: nextId(), role: 'assistant', text: '', tools: [] };
        setItems(prev => [...prev, item]);
        return;
      }
      if (event.type === 'agent_start') setBusy(true);
      if (event.type === 'message_start' && message?.role === 'user') {
        const entries = messagesToItems([event.message]);
        setItems(prev => [...prev, ...entries.map(item => ({ ...item, id: nextId() }))]);
        return;
      }
      const sub = event.assistantMessageEvent;
      if (event.type === 'message_update' && sub?.type === 'thinking_delta' && sub.delta) {
        ensureAssistant(item => ({ ...item, thinking: (item.thinking || '') + sub.delta }));
        return;
      }
      if (event.type === 'message_update' && sub?.type === 'text_delta' && sub.delta) {
        const delta = sub.delta;
        ensureAssistant(item => ({ ...item, text: item.text + delta }));
        return;
      }
      if (event.type === 'message_end' && message?.role === 'assistant') {
        if (message.errorMessage) {
          setError(message.errorMessage);
          return;
        }
        const text = extractAssistantText(event.message);
        if (text !== null) {
          ensureAssistant(item => ({ ...item, text, thinking: thinkingText(message), ...metadata(message) }));
        }
        return;
      }
      if (event.type === 'tool_execution_start') {
        const id = event.toolCallId || nextId();
        const name = event.toolName || 'tool';
        const detail = summarize(event.args);
        ensureAssistant(item => ({
          ...item,
          tools: [...item.tools, { id, name, status: 'running', args: detail, detail: '' }]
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
        setCompacting(false);
        setBusy(false);
        if (event.type === 'agent_settled') void refreshAll();
        else refreshSafety();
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
    [appendSystem, ensureAssistant, loadMessages, nextId, refreshAll, refreshWork, refreshSafety]
  );

  useEffect(() => {
    let mounted = true;
    const source = apiRef.current.subscribe(handleEvent);
    source.addEventListener('open', refreshWork);
    source.addEventListener('open', refreshSafety);
    refreshSafety();
    refreshWork();
    void apiRef.current.command<{ isStreaming: boolean; isCompacting: boolean }>({ type: 'get_state' })
      .then(state => { if (mounted) { setBusy(state.isStreaming); setCompacting(state.isCompacting); } })
      .catch(err => setError(String(err)));
    void refreshAll().then(() => {
      if (mounted) {
        void loadMessages();
      }
    });
    return () => {
      mounted = false;
      source.close();
    };
  }, [handleEvent, loadMessages, refreshAll, refreshWork, refreshSafety]);

  useEffect(() => {
    if (follow.current && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [items]);

  const act = async (change: Record<string, unknown>) => {
    setPosting(true);
    setError(null);
    try {
      const result = await apiRef.current.work(change);
      setWork(result);
      if (result.restored) {
        setFiles(prev => [...prev, ...result.restored!.files]);
        draft(result.restored.text);
      }
    } catch (err) {
      setError(String(err));
      throw err;
    } finally {
      setPosting(false);
    }
  };
  const updateQueue = (action: string, id?: string) => {
    void act({action,id}).catch(() => refreshWork());
  };

  const send = () => {
    const text = input.trim();
    if (!text && !files.length) return;
    follow.current = true;
    setInput('');
    setFiles([]);
    void act({action:'enqueue', payload:{ text, files, message:promptWithFiles(text,files) }})
      .catch(() => {
        setFiles(prev => [...files,...prev]);
        setInput(prev => [text,prev].filter(Boolean).join('\n'));
      });
  };

  const abort = async () => {
    try { await act({action:'pause'}); } catch { /* Always allow stopping. */ }
    await runCommand({ type: 'abort' });
  };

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
    setPane(null);
    follow.current = true;
    void runCommand({ type: 'new_session' }, loadMessages);
  }, [loadMessages, runCommand]);

  const onSwitch = useCallback(
    (sessionFile: string) => {
      setPane(null);
      follow.current = true;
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

  const branch = async (remaining: number) => {
    setPosting(true);
    setError(null);
    try {
      const api = apiRef.current;
      let command: Record<string, unknown> = { type: 'clone' };
      if (remaining) {
        // Follow the active leaf only. Other branches can contain identical prompts.
        type Node = { entry: { id: string; parentId?: string; message?: { role: string } }; children: Node[] };
        const { tree, leafId } = await api.command<{ tree: Node[]; leafId: string }>({ type: 'get_tree' });
        const entries = new Map<string, Node['entry']>();
        const stack = [...tree];
        while (stack.length) {
          const node = stack.pop()!;
          entries.set(node.entry.id, node.entry);
          stack.push(...node.children);
        }
        let cursor = entries.get(leafId);
        while (cursor) {
          if (cursor.message?.role === 'user' && --remaining === 0) break;
          cursor = cursor.parentId ? entries.get(cursor.parentId) : undefined;
        }
        if (!cursor) throw new Error('未找到分支位置，请刷新会话');
        command = { type: 'fork', entryId: cursor.id };
      }
      const result = await api.command<{ cancelled?: boolean }>(command);
      if (result.cancelled) return;
      await loadMessages();
      await refreshAll();
      follow.current = true;
      editor.current?.focus();
    } catch (err) {
      setError(String(err));
    } finally {
      setPosting(false);
    }
  };

  const onCompact = useCallback(() => {
    setPosting(true);
    void runCommand({ type: 'compact' }, loadMessages).finally(() => setPosting(false));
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
      void runCommand({ type: 'set_thinking_level', level }, () => {
        try { localStorage.setItem('pi.thinking.' + currentModel, level); } catch { /* private browser */ }
      });
    },
    [runCommand, currentModel]
  );

  const onConfigApplied = useCallback(async () => {
    refreshWork();
    await refreshAll();
    await loadMessages();
  }, [loadMessages, refreshAll, refreshWork]);

  const sessionProps: SessionWorkspaceProps = {
    sessions,
    activeSessionFile,
    busy: !!safety?.stopped || busy || compacting || posting || queue.length > 0,
    models,
    currentModel,
    thinkingLevels,
    thinkingLevel,
    stats,
    onRefresh: () => void refreshAll(),
    onNew,
    onSwitch,
    onRename,
    onDelete,
    onExport,
    onSelectModel,
    onSelectThinking,
    onCompact
  };

  const draft = (value: string) => {
    setPane(null);
    setInput(prev => prev ? prev + '\n' + value : value);
    editor.current?.focus();
  };

  const insertPath = (path: string) => {
    setPane(null);
    editor.current?.focus();
    setInput(prev => `${prev}${prev && !prev.endsWith(' ') ? ' ' : ''}@${path} `);
  };

  const emergency = <button className="pi-app-btn pi-emergency" onClick={() =>
    void protect({action:safety?.stopped ? 'resume' : 'stop'})}>
    {safety?.stopped ? '解除停止' : '全部停止'}
  </button>;
  const notice = safety?.stopped ?
    <div className="pi-rpc-error" role="alert">代理已锁定。解除停止后，队列仍需手动继续。</div> :
    safety && <Approvals state={safety} act={protect}/>;
  const stream = <MessageStream items={items} listRef={listRef} follow={follow} draft={draft} restore={added => setFiles(prev => [...prev, ...added])} branch={branch} locked={sessionProps.busy} />;
  const composer = (
    <>
      {retry && <div className="pi-queue">{retry}
        <button onClick={() => void runCommand({type:'abort_retry'})}>取消重试</button>
      </div>}
      {!!queue.length && <div className="pi-queue">
        {work.error && <div role="alert">{work.error}</div>}
        <div><span>待发 · {queue.length}</span>
          <button disabled={posting} onClick={() => updateQueue(paused ? 'resume' : 'pause')}>
            {paused ? '继续队列' : '暂停队列'}
          </button>
        </div>
        {queue.map((q,i) => <div key={q.id}>
          <span title={q.text}>{paused ? '已暂停' : '完成后追加'} · {q.text}{q.count ? ' · 附件 ' + q.count : ''}</span>
          {i > 0 && <button disabled={posting} onClick={() => updateQueue('first',q.id)}>置顶</button>}
          <button disabled={posting || compacting} title={busy ? '即时插入' : '立即发送'}
            onClick={() => updateQueue('insert',q.id)}>↥</button>
          <button disabled={posting} title="撤回到输入框" onClick={() => updateQueue('withdraw',q.id)}>×</button>
        </div>)}
      </div>}
      {!safety?.stopped && <Composer api={apiRef.current} files={files} setFiles={setFiles}
        actions={{
          new: { description: '新建会话', run: onNew },
          compact: { description: '压缩当前上下文', run: onCompact },
          safety: { description: '安全策略与检查点', run: () => setPane('safety') },
          team: { description: '团队任务', run: () => setPane('team') },
          tree: { description: '完整会话树', run: () => {setTree(true);setPane('sessions');} },
          history: { description: '历史会话', run: () => {setTree(false);setPane('sessions');} },
          files: { description: '文件与 Git', run: () => { setPane('files'); setRightTab('files'); } },
          settings: { description: '模型与配置', run: () => { setPane('config'); setRightTab('config'); } },
          ...(busy ? { stop: { description: '停止执行', run: () => void abort() } } : {})
        }}
        session={sessionProps} editor={editor} input={input} setInput={setInput} send={send} busy={busy} abort={abort} />}
    </>
  );
  const dialogNode = dialog ? (
    <DialogOverlay
      dialog={dialog}
      dialogValue={dialogValue}
      setDialogValue={setDialogValue}
      answerDialog={answerDialog}
    />
  ) : null;

  const activeSession = sessions.find(session => session.sessionFile === activeSessionFile);

  if (layout === 'full') {
    return (
      <div className="pi-app-root" onKeyDown={e => {
        if (e.key === 'Escape' && !dialog) setPane(null);
      }}>
        <header className="pi-app-header">
          <div className="pi-app-brand">
            <span className="pi-app-brand-mark" title="Pi Coding Agent">π</span>
              <strong className="pi-app-brand-name">Pi Coding Agent</strong>

          </div>
          <div className="pi-app-status">
            {status ? (
              status.available ? (
                <>
                  <span className="pi-app-chip" title={status.cwd}>{status.cwd.split(/[\\/]/).filter(Boolean).pop() || status.cwd}</span>
                  <span className="pi-app-chip">{activeSession?.name || activeSession?.title || '新会话'}</span>
                </>
              ) : (
                <span className="pi-app-chip pi-app-chip-warn">未检测到 pi 命令</span>
              )
            ) : (
              <span className="pi-app-chip">连接中…</span>
            )}
          </div>
          <nav className="pi-nav" aria-label="工作区">
            {(['sessions', 'files', 'team', 'safety', 'config'] as const).map(key => (
              <button key={key} aria-pressed={pane === key} onClick={() => {
                setPane(pane === key ? null : key);
                if (key === 'files' || key === 'config') setRightTab(key);
              }}>
                {{ sessions: '历史会话', files: '文件 / Git', team: '团队', safety: '安全', config: '配置' }[key]}
              </button>
            ))}
            <span role="status">{safety?.stopped ? '已锁定' : compacting ? '压缩上下文中…' : busy ? '执行中…' : status?.available ? '已连接' : '未连接'}</span>
          </nav>
          <div className="pi-app-header-actions">
            <button className="pi-app-btn" disabled={sessionProps.busy} onClick={onNew} title="新建独立会话">＋<span> 新建会话</span></button>
            <button className="pi-app-btn" onClick={() => void refreshAll()} title="刷新状态">↻</button>
            {emergency}
          </div>
        </header>


        <div className="pi-app-body">
          <aside hidden={pane !== 'sessions'} className="pi-app-left">
            <div className="pi-scope pi-tree-tabs">
              <button aria-pressed={!tree} onClick={() => setTree(false)}>历史会话</button>
              <button aria-pressed={tree} onClick={() => setTree(true)}>会话树</button>
            </div>
            {tree && pane === 'sessions' ? <SessionTree api={apiRef.current} locked={sessionProps.busy}
              fork={entryId => {
                setPane(null);
                void runCommand({ type:'fork', entryId }, loadMessages);
              }}/> : <SessionWorkspace {...sessionProps} />}
          </aside>
          <main className="pi-app-center">
            {error && <div className="pi-rpc-error">{error}</div>}
            {stream}
            {notice}
            {composer}
          </main>
          <RightPane hidden={!pane || pane === 'sessions'}>
            {(pane === 'team' || pane === 'safety') && error &&
              <div role="alert" className="pi-rpc-error">{error}</div>}
            {pane === 'safety' && (safety
              ? <SafetyPanel state={safety} act={protect} models={models}/>
              : <button onClick={refreshSafety}>重新加载策略</button>)}
            <div hidden={pane !== 'team'} className="pi-app-tab-content">
              <TeamPanel models={models} work={work} act={act} draft={draft}/>
            </div>
            <div hidden={pane !== 'files' && pane !== 'config'} className="pi-app-tab-content">
              {rightTab === 'files' ? (
                <FileGitPanel
                  api={apiRef.current}
                  cwd={status?.cwd || ''}
                  onInsertPath={insertPath}
                  onApplied={onConfigApplied}
                  onClose={() => setPane(null)}
                  embedded
                />
              ) : (
                <ModelConfigPanel
                  api={apiRef.current}
                  onApplied={onConfigApplied}
                  onClose={() => setPane(null)}
                  embedded
                />
              )}
            </div>
          </RightPane>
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
          {emergency}
          <button className="pi-rpc-link" onClick={() => setPane(pane==='safety'?null:'safety')}>安全</button>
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
          <button className="pi-rpc-button" disabled={sessionProps.busy} onClick={onNew} title="新建独立会话">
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
      {pane==='safety' && safety ? <SafetyPanel state={safety} act={protect} models={models}/> : stream}
      {notice}
      {composer}
      {dialogNode}
    </div>
  );
};

const MessageStream: React.FC<{
  items: ChatItem[];
  listRef: React.RefObject<HTMLDivElement>;
  follow: React.MutableRefObject<boolean>;
  draft: (value: string) => void;
  restore: (files: Attachment[]) => void;
  branch: (remaining: number) => void;
  locked: boolean;
}> = ({ items, listRef, follow, draft, restore, branch, locked }) => (
  <div className="pi-rpc-messages" ref={listRef} onScroll={e => {
    const el = e.currentTarget;
    follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  }}>
    {items.length === 0 && (
      <div className="pi-rpc-empty">
        <b>π</b>
        <h2>今天想做点什么？</h2>
        <p>Pi 按安全策略访问工作区。选择示例后可编辑再发送。</p>
        {[
          ['了解项目', '梳理当前项目的目录结构、入口和运行步骤。只读分析，不修改文件。'],
          ['探索数据', '请找出工作目录中的数据文件，概述字段、数据分布和缺失情况。'],
          ['检查 Notebook', '检查当前目录中的 Notebook，指出可能导致运行失败的单元格并解释原因。'],
          ['审查改动', '查看 Git 差异，按影响程度列出潜在问题和建议补充的测试。']
        ].map(([label, prompt]) => (
          <button key={label} onClick={() => draft(prompt)}>{label}<span>↗</span></button>
        ))}
      </div>
    )}
    <div className="pi-thread">
    {items.map((item, index) => (
      <div key={item.id} className={`pi-rpc-message pi-rpc-${item.role}`}>
        {item.thinking && <details className="pi-rpc-tool pi-thinking">
          <summary>思考过程</summary><pre>{item.thinking}</pre>
        </details>}
        {item.images?.map((f, i) => f.image && <img key={i} className="pi-message-image" alt={f.name}
          src={'data:' + f.image.mimeType + ';base64,' + f.image.data} />)}
        {item.text && <div className="pi-rpc-text">{item.role === 'assistant' ? <MarkdownRenderer content={item.text} /> : item.text}</div>}
        {item.tools.map(tool => (
          <details key={tool.id} className={`pi-rpc-tool pi-rpc-tool-${tool.status}`}>
            <summary>{tool.name} · {{ running: '执行中', done: '完成', error: '失败' }[tool.status]}</summary>
            {tool.args && <pre>{tool.args}</pre>}
            {tool.detail && <pre>{tool.detail}</pre>}
          </details>
        ))}
        {item.role !== 'system' && <div className="pi-message-actions">
          {item.model && <small>{item.model}{item.tokens != null ? ' · ' + item.tokens + ' 输出 tokens' : ''}</small>}
          {item.text && <CopyMessage text={item.text} />}
          {item.role === 'user' && <button title="放回输入框编辑" onClick={() => {
            draft(item.text);
            restore(item.images || []);
          }}><svg viewBox="0 0 20 20"><path d="M4 12L14 2l4 4-10 10-5 1zM12 4l4 4"/></svg></button>}
        {item.role === 'assistant' && items[index + 1]?.role !== 'assistant' && (
          <button className="pi-fork" disabled={locked} title="从这里创建分支，保留此前对话"
            onClick={() => branch(items.slice(index + 1).filter(m => m.role === 'user').length)}>
            <svg width="16" height="16" viewBox="0 0 20 20" stroke="currentColor" fill="none" strokeWidth="1.6">
              <circle cx="5" cy="4" r="2"/><circle cx="15" cy="4" r="2"/><circle cx="5" cy="16" r="2"/>
              <path d="M5 6v8m10-8c0 6-10 2-10 8"/>
            </svg>
          </button>
        )}
        </div>}
      </div>
    ))}
    </div>
  </div>
);

function CopyMessage({ text }: { text: string }) {
  const [result, setResult] = useState('');
  return <button title="复制消息" onClick={async () => {
    try {
      await navigator.clipboard.writeText(text);
      setResult('✓');
    } catch {
      setResult('复制失败');
    }
    window.setTimeout(() => setResult(''), 1600);
  }}>{result || <svg viewBox="0 0 20 20"><rect x="7" y="7" width="10" height="10" rx="2"/><path d="M12 5V3H3v9h2"/></svg>}</button>;
}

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

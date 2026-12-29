import { getHeaders } from '../services/headers';
/**
 * API client for the pi RPC Jupyter Server extension.
 *
 * All requests are relative to PageConfig.getBaseUrl(), so the extension works
 * under any JupyterHub --base-url (including per-instance UUID prefixes).
 */

import { PageConfig } from '@jupyterlab/coreutils';

export interface PiStatus {
  available: boolean;
  running: boolean;
  command: string;
  cwd: string;
  agentDir: string | null;
  error: string | null;
}

export interface PiSessionInfo {
  id: string;
  name: string;
  title: string;
  timestamp: string;
  cwd: string;
  sessionFile: string;
  messageCount: number;
  userMessages: number;
  branchCount: number;
  mtime: number;
}

export interface PiModelInfo {
  id: string;
  name?: string;
  provider?: string;
  api?: string;
}

export interface PiSessionStats {
  sessionFile?: string;
  sessionId?: string;
  userMessages?: number;
  assistantMessages?: number;
  toolCalls?: number;
  totalMessages?: number;
  tokens?: { total?: number; input?: number; output?: number };
  cost?: number;
  contextUsage?: { tokens?: number; contextWindow?: number; percent?: number };
}

export interface PiForkMessage {
  entryId: string;
  text: string;
}

export interface PiExtensionUiRequest {
  id: string;
  method: 'select' | 'confirm' | 'input' | 'editor' | 'notify' | 'setStatus' | 'setWidget' | 'setTitle' | string;
  title?: string;
  message?: string;
  placeholder?: string;
  prefill?: string;
  options?: string[];
  value?: unknown;
  timeout?: number;
}

export interface PiProviderConfig {
  id: string;
  baseUrl: string;
  api: string;
  apiKeyHint: string;
  hasKey: boolean;
  models: string[];
  reasoning?: Record<string, boolean>;
  authType: string;
}

export interface PiConfigView {
  agentDir: string;
  providers: PiProviderConfig[];
  defaults: {
    defaultProvider: string;
    defaultModel: string;
  };
}

export interface PiConfigTestResult {
  ok: boolean;
  status: number;
  latencyMs: number;
  message: string;
}

export interface PiSkill {
  name: string;
  description: string;
  disableModelInvocation: boolean;
  instructions: string;
  source: string;
}

export interface PiMcpServer {
  name: string;
  transport: string;
  command: string;
  args: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  description: string;
  enabled: boolean;
  exposure: string;
  timeout?: number | null;
}

export interface PiPluginView {
  packages: unknown[];
  extensions: string[];
  builtins: { name: string; enabled: boolean }[];
  discovered: { name: string; path: string }[];
}

export interface PiResourcesView {
  agentDir: string;
  skills: PiSkill[];
  mcp: PiMcpServer[];
  plugins: PiPluginView;
}

export interface PiFileEntry {
  name: string;
  path: string;
  type: 'file' | 'dir';
  size: number;
  mtime: number;
}

export interface PiFileTree {
  root: string;
  path: string;
  entries: PiFileEntry[];
  truncated: boolean;
}

export interface PiFileContent {
  path: string;
  binary: boolean;
  size: number;
  truncated?: boolean;
  content: string;
}

export interface PiGitStatus {
  isRepo: boolean;
  root?: string;
  branch?: string;
  changes: { status: string; path: string }[];
}

export interface PiGitDiff {
  path: string;
  unstaged: string;
  staged: string;
}

export interface PiWorktree {
  path: string;
  head: string;
  branch: string;
  detached: boolean;
  bare: boolean;
}

export interface PiAssistantEvent {
  type: string;
  id?: string;
  command?: string;
  success?: boolean;
  error?: string;
  assistantMessageEvent?: {
    type: string;
    contentIndex?: number;
    delta?: string;
    content?: string;
    id?: string;
    toolName?: string;
    reason?: string;
    error?: string;
  };
  toolCallId?: string;
  toolName?: string;
  args?: Record<string, unknown>;
  partialResult?: unknown;
  result?: unknown;
  isError?: boolean;
  durationMs?: number;
  aborted?: boolean;
  willRetry?: boolean;
  commandResult?: unknown;
  returncode?: number | null;
  data?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface PiCommand { name: string; description: string; source?: string }
export interface MarketPackage { name: string; version: string; description: string; author: string }
export interface Expert { scope?: string; readOnly?: boolean; role: string; task: string; model?: string; provider?: string }
export type TeamMode = 'parallel' | 'pipeline' | 'lead' | 'worktree';
export interface Team {
  mode?: TeamMode; base?: string;
  id: string; goal: string; status: string; created: number; model: string; report: string;
  jobs: (Expert & {status: string; report: string; worktree?: string; branch?: string; changes?: string})[];
}
export interface WorkState {
  queue: {id: string; text: string; count: number}[];
  paused: boolean; error: string; teams: Team[]; handoff: string;
  restored?: {text: string; files: import('./Composer').Attachment[]};
}
export interface Preferences {
  retry: {enabled: boolean; maxRetries: number; baseDelayMs: number; maxAgentDelayMs: number};
  path: string;
  rules: string;
  packages: string[];
  results?: MarketPackage[];
}

export class PiRpcApi {
  async safety(change?: Record<string, unknown>): Promise<import('./SafetyPanel').SafetyState> {
    const res = await fetch(this._endpoint('safety'), change ? {
      method: 'POST', headers: getHeaders(), body: JSON.stringify(change)
    } : {});
    if (!res.ok) throw Error((await res.json().catch(() => ({}))).error || res.statusText);
    return res.json();
  }

  async work(change?: Record<string, unknown>): Promise<WorkState> {
    const res = await fetch(this._endpoint('work'), change ? {
      method: 'POST', headers: getHeaders(), body: JSON.stringify(change)
    } : {});
    if (!res.ok) throw Error((await res.json().catch(() => ({}))).error || res.statusText);
    return res.json();
  }

  async commands(): Promise<PiCommand[]> {
    const result = await this.command<{ commands: PiCommand[] }>({ type: 'get_commands' });
    return result.commands || [];
  }

  async preferences(scope: string, query?: string, change?: Record<string, unknown>): Promise<Preferences> {
    const params = new URLSearchParams({ scope });
    if (query !== undefined) params.set('query', query);
    const res = await fetch(this._endpoint('preferences?' + params.toString()), change ? {
      method: 'POST', headers: getHeaders(), body: JSON.stringify({ scope, ...change })
    } : {});
    if (!res.ok) throw Error((await res.json().catch(() => ({}))).error || res.statusText);
    return res.json();
  }

  private _endpoint(path: string): string {
    const base = PageConfig.getBaseUrl().replace(/\/+$/, '');
    return `${base}/pi-rpc/${path}`;
  }

  async status(): Promise<PiStatus> {
    const res = await fetch(this._endpoint('status'));
    if (!res.ok) {
      throw new Error(`Status request failed: ${res.status}`);
    }
    return res.json();
  }

  async state(): Promise<Record<string, unknown>> {
    const res = await fetch(this._endpoint('state'));
    if (!res.ok) {
      throw new Error(`State request failed: ${res.status}`);
    }
    const data = await res.json();
    return data.state ?? {};
  }

  async sessions(): Promise<{ sessions: PiSessionInfo[]; activeSessionFile: string | null }> {
    const res = await fetch(this._endpoint('sessions'));
    if (!res.ok) {
      throw new Error(`Sessions request failed: ${res.status}`);
    }
    return res.json();
  }

  async deleteSession(sessionFile: string): Promise<void> {
    const res = await fetch(this._endpoint('sessions'), {
      method: 'DELETE',
      headers: getHeaders(),
      body: JSON.stringify({ sessionPath: sessionFile })
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Delete session failed: ${res.status}`);
    }
  }

  async command<T = Record<string, unknown>>(payload: Record<string, unknown>): Promise<T> {
    const res = await fetch(this._endpoint('command'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Command failed: ${res.status}`);
    }
    const body = await res.json();
    const response = body.response ?? {};
    if (response.success === false) {
      throw new Error(response.error || `pi command '${payload.type}' failed`);
    }
    return (response.data ?? {}) as T;
  }

  async extensionUiResponse(payload: Record<string, unknown>): Promise<void> {
    const res = await fetch(this._endpoint('extension-ui-response'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      throw new Error(`Extension UI response failed: ${res.status}`);
    }
  }

  async prompt(message: string): Promise<void> {
    const res = await fetch(this._endpoint('prompt'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify({ message })
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Prompt failed: ${res.status}`);
    }
  }

  async abort(): Promise<void> {
    const res = await fetch(this._endpoint('abort'), { method: 'POST', headers: getHeaders() });
    if (!res.ok) {
      throw new Error(`Abort failed: ${res.status}`);
    }
  }

  async reset(): Promise<void> {
    const res = await fetch(this._endpoint('reset'), { method: 'POST', headers: getHeaders() });
    if (!res.ok) {
      throw new Error(`Reset failed: ${res.status}`);
    }
  }

  async getConfig(): Promise<PiConfigView> {
    const res = await fetch(this._endpoint('config'));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Config request failed: ${res.status}`);
    }
    return res.json();
  }

  async saveConfig(payload: Record<string, unknown>): Promise<PiConfigView> {
    const res = await fetch(this._endpoint('config'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify(payload)
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || `Save config failed: ${res.status}`);
    }
    return body.config;
  }

  async deleteConfig(providerId: string): Promise<PiConfigView> {
    const res = await fetch(this._endpoint('config'), {
      method: 'DELETE',
      headers: getHeaders(),
      body: JSON.stringify({ providerId })
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || `Delete config failed: ${res.status}`);
    }
    return body.config;
  }

  async testConfig(payload: Record<string, unknown>): Promise<PiConfigTestResult> {
    const res = await fetch(this._endpoint('config/test'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify(payload)
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || `Config test failed: ${res.status}`);
    }
    return body;
  }

  async getResources(): Promise<PiResourcesView> {
    const res = await fetch(this._endpoint('resources'));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Resources request failed: ${res.status}`);
    }
    return res.json();
  }

  async saveResource(
    kind: 'skill' | 'mcp' | 'plugin',
    payload: Record<string, unknown>,
    remove = false
  ): Promise<PiResourcesView> {
    const res = await fetch(this._endpoint(`resources/${kind}`), {
      method: remove ? 'DELETE' : 'POST',
      headers: getHeaders(),
      body: JSON.stringify(payload)
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || `Resource update failed: ${res.status}`);
    }
    return body.resources;
  }

  async fileTree(path = '', depth = 2): Promise<PiFileTree> {
    const res = await fetch(
      this._endpoint(`files/tree?path=${encodeURIComponent(path)}&depth=${depth}`)
    );
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `File tree failed: ${res.status}`);
    }
    return res.json();
  }

  async fileRead(path: string): Promise<PiFileContent> {
    const res = await fetch(this._endpoint(`files/read?path=${encodeURIComponent(path)}`));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `File read failed: ${res.status}`);
    }
    return res.json();
  }

  async gitStatus(): Promise<PiGitStatus> {
    const res = await fetch(this._endpoint('git/status'));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Git status failed: ${res.status}`);
    }
    return res.json();
  }

  async gitDiff(path = ''): Promise<PiGitDiff> {
    const res = await fetch(this._endpoint(`git/diff?path=${encodeURIComponent(path)}`));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Git diff failed: ${res.status}`);
    }
    return res.json();
  }

  async worktrees(): Promise<PiWorktree[]> {
    const res = await fetch(this._endpoint('git/worktrees'));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Worktree list failed: ${res.status}`);
    }
    const data = await res.json();
    return data.worktrees || [];
  }

  async worktreeAdd(
    path: string,
    branch: string,
    createBranch: boolean,
    activate: boolean
  ): Promise<PiWorktree[]> {
    const res = await fetch(this._endpoint('git/worktrees'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify({ path, branch, createBranch, activate })
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || `Worktree add failed: ${res.status}`);
    }
    return body.worktrees || [];
  }

  async worktreeRemove(path: string): Promise<PiWorktree[]> {
    const res = await fetch(this._endpoint('git/worktrees'), {
      method: 'DELETE',
      headers: getHeaders(),
      body: JSON.stringify({ path })
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || `Worktree remove failed: ${res.status}`);
    }
    return body.worktrees || [];
  }

  async worktreeActivate(path: string): Promise<void> {
    const res = await fetch(this._endpoint('git/activate'), {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify({ path })
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `Worktree activate failed: ${res.status}`);
    }
  }

  subscribe(onEvent: (event: PiAssistantEvent) => void): EventSource {
    const source = new EventSource(this._endpoint('events'));
    source.onmessage = (msg: MessageEvent) => {
      try {
        onEvent(JSON.parse(msg.data) as PiAssistantEvent);
      } catch (err) {
        console.error('Failed to parse pi RPC event', err);
      }
    };
    return source;
  }
}

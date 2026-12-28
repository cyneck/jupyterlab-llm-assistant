/**
 * File explorer / preview and Git diff / worktree panel for pi coding agent.
 * All paths are relative to pi's active working directory (bridge.cwd).
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  PiFileContent,
  PiFileEntry,
  PiFileTree,
  PiGitDiff,
  PiGitStatus,
  PiRpcApi,
  PiWorktree
} from './api';

interface Props {
  api: PiRpcApi;
  cwd: string;
  onInsertPath: (path: string) => void;
  onApplied: () => Promise<void> | void;
  onClose: () => void;
  embedded?: boolean;
}

type Tab = 'files' | 'git';

export const FileGitPanel: React.FC<Props> = ({ api, cwd, onInsertPath, onApplied, onClose, embedded = false }) => {
  const [tab, setTab] = useState<Tab>('files');
  const [dir, setDir] = useState('');
  const [tree, setTree] = useState<PiFileTree | null>(null);
  const [preview, setPreview] = useState<PiFileContent | null>(null);
  const [gitStatus, setGitStatus] = useState<PiGitStatus | null>(null);
  const [diff, setDiff] = useState<PiGitDiff | null>(null);
  const [diffPath, setDiffPath] = useState('');
  const [worktrees, setWorktrees] = useState<PiWorktree[]>([]);
  const [wtPath, setWtPath] = useState('');
  const [wtBranch, setWtBranch] = useState('');
  const [wtActivate, setWtActivate] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadDir = useCallback(
    async (path: string) => {
      setError(null);
      try {
        const result = await api.fileTree(path, 1);
        setTree(result);
        setDir(path);
      } catch (err) {
        setError(String(err));
      }
    },
    [api]
  );

  const loadGit = useCallback(async () => {
    setError(null);
    try {
      const [status, trees] = await Promise.all([api.gitStatus(), api.worktrees()]);
      setGitStatus(status);
      setWorktrees(trees);
    } catch (err) {
      const message = String(err);
      // A plain workspace (e.g. /opt/ml/code) is not a git repository.
      // This is expected, not an error worth showing in the UI.
      if (/not a git repository/i.test(message)) {
        setGitStatus(null);
        setWorktrees([]);
      } else {
        setError(message);
      }
    }
  }, [api]);

  useEffect(() => {
    setPreview(null);
    setDiff(null);
    void loadDir('');
    void loadGit();
  }, [cwd, loadDir, loadGit]);

  const onEntry = (entry: PiFileEntry) => {
    if (entry.type === 'dir') {
      setPreview(null);
      void loadDir(entry.path);
      return;
    }
    setError(null);
    void (async () => {
      try {
        setPreview(await api.fileRead(entry.path));
      } catch (err) {
        setError(String(err));
      }
    })();
  };

  const onParent = () => {
    const parts = dir.split('/').filter(Boolean);
    parts.pop();
    void loadDir(parts.join('/'));
  };

  const onDiff = (path: string) => {
    setDiffPath(path);
    setError(null);
    void (async () => {
      try {
        setDiff(await api.gitDiff(path));
      } catch (err) {
        setError(String(err));
      }
    })();
  };

  const onWorktreeAdd = () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    void (async () => {
      try {
        const trees = await api.worktreeAdd(wtPath.trim(), wtBranch.trim(), true, wtActivate);
        setWorktrees(trees);
        setWtPath('');
        setWtBranch('');
        setNotice(wtActivate ? '已创建并激活 worktree。' : '已创建 worktree。');
        await loadGit();
        await onApplied();
      } catch (err) {
        setError(String(err));
      } finally {
        setBusy(false);
      }
    })();
  };

  const onWorktreeActivate = (path: string) => {
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        await api.worktreeActivate(path);
        setNotice(`已切换工作目录：${path}`);
        await onApplied();
      } catch (err) {
        setError(String(err));
      } finally {
        setBusy(false);
      }
    })();
  };

  const onWorktreeRemove = (path: string) => {
    if (!window.confirm(`移除 worktree「${path}」？仅当该目录无未提交改动时才能移除。`)) {
      return;
    }
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        setWorktrees(await api.worktreeRemove(path));
        await loadGit();
        await onApplied();
      } catch (err) {
        setError(String(err));
      } finally {
        setBusy(false);
      }
    })();
  };

  return (
    <div className={`pi-rpc-config${embedded ? ' pi-rpc-config-embedded' : ''}`}>
      {!embedded && (
        <div className="pi-rpc-config-header">
          <span className="pi-rpc-title">文件 / Git</span>
          <button className="pi-rpc-link" onClick={onClose} title="返回对话">
            返回
          </button>
        </div>
      )}
      <div className="pi-rpc-config-tabs">
        <button
          className={`pi-rpc-link ${tab === 'files' ? 'pi-rpc-tab-active' : ''}`}
          onClick={() => setTab('files')}
        >
          文件
        </button>
        <button
          className={`pi-rpc-link ${tab === 'git' ? 'pi-rpc-tab-active' : ''}`}
          onClick={() => setTab('git')}
        >
          Git / Worktree
        </button>
      </div>
      <div className="pi-rpc-config-body">
        {tab === 'files' ? (
          <>
            <div className="pi-rpc-hint pi-rpc-config-dir">工作目录：{cwd}</div>
            <div className="pi-rpc-inline-actions" style={{ marginBottom: 8 }}>
              <button className="pi-rpc-button" onClick={onParent} disabled={!dir}>
                上级
              </button>
              <span className="pi-rpc-hint">/{dir}</span>
              <button className="pi-rpc-link" onClick={() => void loadDir(dir)}>
                刷新
              </button>
            </div>
            <div className="pi-rpc-file-list">
              {(tree?.entries || []).map(entry => (
                <div
                  key={entry.path}
                  className="pi-rpc-file-row"
                  onClick={() => onEntry(entry)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={e => {
                    if (e.key === 'Enter') {
                      onEntry(entry);
                    }
                  }}
                >
                  <span>{entry.type === 'dir' ? '📁 ' : '📄 '}{entry.name}</span>
                  {entry.type === 'file' && (
                    <span className="pi-rpc-hint">{entry.size} B</span>
                  )}
                </div>
              ))}
            </div>
            {preview && (
              <div className="pi-rpc-preview">
                <div className="pi-rpc-inline-actions">
                  <strong className="pi-rpc-hint">{preview.path}</strong>
                  <button
                    className="pi-rpc-link"
                    onClick={() => onInsertPath(preview.path)}
                    title="把 @路径插入输入框，便于让 pi 读取该文件"
                  >
                    插入 @路径
                  </button>
                </div>
                <pre className="pi-rpc-code">{preview.content}</pre>
              </div>
            )}
          </>
        ) : (
          <>
            <div className="pi-rpc-config-section">
              <label className="pi-rpc-field-label">
                当前分支：{gitStatus?.branch || '（非 Git 仓库）'}
              </label>
              {gitStatus && gitStatus.changes.length === 0 && (
                <div className="pi-rpc-hint">工作区干净，无变更。</div>
              )}
              <div className="pi-rpc-file-list">
                {(gitStatus?.changes || []).map(change => (
                  <div
                    key={`${change.status}-${change.path}`}
                    className="pi-rpc-file-row"
                    onClick={() => onDiff(change.path)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={e => {
                      if (e.key === 'Enter') {
                        onDiff(change.path);
                      }
                    }}
                  >
                    <span><code>{change.status}</code> {change.path}</span>
                    <span className="pi-rpc-hint">查看 diff</span>
                  </div>
                ))}
              </div>
            </div>
            {diff && (
              <div className="pi-rpc-preview">
                <div className="pi-rpc-inline-actions">
                  <strong className="pi-rpc-hint">diff: {diff.path || '全部'}</strong>
                  <button className="pi-rpc-link" onClick={() => setDiff(null)}>
                    收起
                  </button>
                </div>
                {diff.staged && <pre className="pi-rpc-code">--- staged ---\n{diff.staged}</pre>}
                {diff.unstaged && <pre className="pi-rpc-code">{diff.unstaged}</pre>}
                {!diff.staged && !diff.unstaged && (
                  <div className="pi-rpc-hint">无差异。</div>
                )}
              </div>
            )}
            <div className="pi-rpc-config-section">
              <label className="pi-rpc-field-label">Git Worktree</label>
              <div className="pi-rpc-provider-list">
                {worktrees.map(wt => (
                  <div key={wt.path} className="pi-rpc-provider">
                    <div className="pi-rpc-hint">{wt.path}</div>
                    <div className="pi-rpc-hint">
                      {wt.branch || '(detached)'} · {wt.head.slice(0, 8)}
                    </div>
                    <div className="pi-rpc-inline-actions">
                      <button
                        className="pi-rpc-link"
                        onClick={() => onWorktreeActivate(wt.path)}
                        disabled={busy || wt.path === cwd}
                      >
                        {wt.path === cwd ? '当前目录' : '激活'}
                      </button>
                      {wt.path !== cwd && (
                        <button
                          className="pi-rpc-link pi-rpc-danger"
                          onClick={() => onWorktreeRemove(wt.path)}
                          disabled={busy}
                        >
                          移除
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
            <div className="pi-rpc-config-section">
              <label className="pi-rpc-field-label">新建 Worktree（路径需位于工作目录的父目录下）</label>
              <input
                className="pi-rpc-input"
                value={wtPath}
                onChange={e => setWtPath(e.target.value)}
                placeholder="/opt/ml/code-wt-feature"
              />
              <input
                className="pi-rpc-input"
                style={{ marginTop: 6 }}
                value={wtBranch}
                onChange={e => setWtBranch(e.target.value)}
                placeholder="新分支名，如 feature/xyz"
              />
              <label className="pi-rpc-config-check" style={{ marginTop: 6 }}>
                <input
                  type="checkbox"
                  checked={wtActivate}
                  onChange={e => setWtActivate(e.target.checked)}
                />
                创建后立即切换 pi 工作目录
              </label>
              <button
                className="pi-rpc-button pi-rpc-primary"
                onClick={onWorktreeAdd}
                disabled={busy || !wtPath.trim() || !wtBranch.trim()}
              >
                创建 Worktree
              </button>
            </div>
          </>
        )}
        {notice && <div className="pi-rpc-config-ok">{notice}</div>}
        {error && <div className="pi-rpc-error pi-rpc-config-error">{error}</div>}
      </div>
    </div>
  );
};

export default FileGitPanel;

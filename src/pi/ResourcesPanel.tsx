/**
 * Web configuration for pi skills, MCP servers and plugin packages (M2c).
 *
 * All mutations are written inside <agent-dir> and restart the pi RPC process.
 * Secrets in mcp.json are masked by the server; submitting an empty value keeps
 * the previously stored credential.
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  PiMcpServer,
  PiResourcesView,
  PiRpcApi,
  PiSkill
} from './api';

export type ResourcesSection = 'skills' | 'mcp' | 'plugins';

interface Props {
  api: PiRpcApi;
  section: ResourcesSection;
  onApplied: () => Promise<void> | void;
}

const EMPTY_SKILL = {
  name: '',
  description: '',
  instructions: '# Skill\n\n',
  disableModelInvocation: false
};

const EMPTY_MCP = {
  name: '',
  transport: 'stdio',
  command: '',
  args: '',
  url: '',
  headers: '',
  env: '',
  description: '',
  exposure: 'codemode',
  enabled: true,
  timeout: ''
};

function parseMap(text: string, label: string): Record<string, string> {
  const trimmed = text.trim();
  if (!trimmed) {
    return {};
  }
  const parsed = JSON.parse(trimmed);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error(`${label} 必须是 JSON 对象`);
  }
  const result: Record<string, string> = {};
  for (const [key, value] of Object.entries(parsed)) {
    if (typeof value !== 'string') {
      throw new Error(`${label} 的值必须是字符串`);
    }
    result[key] = value;
  }
  return result;
}

export const ResourcesPanel: React.FC<Props> = ({ api, section, onApplied }) => {
  const [resources, setResources] = useState<PiResourcesView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [commands, setCommands] = useState<Awaited<ReturnType<PiRpcApi['commands']>>>([]);
  const [skill, setSkill] = useState(EMPTY_SKILL);
  const [mcp, setMcp] = useState(EMPTY_MCP);
  const [packageSource, setPackageSource] = useState('');
  const [extensionSource, setExtensionSource] = useState('');

  const refresh = useCallback(async () => {
    const view = await api.getResources();
    setResources(view);
    if (section === 'skills') setCommands(await api.commands());
    return view;
  }, [api, section]);

  useEffect(() => {
    void refresh().catch(err => setError(String(err)));
  }, [refresh]);

  const mutate = async (
    kind: 'skill' | 'mcp' | 'plugin',
    payload: Record<string, unknown>,
    message: string,
    remove = false
  ) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const view = await api.saveResource(kind, payload, remove);
      setResources(view);
      setNotice(`${message}，已重启 pi 进程生效。`);
      await onApplied();
      if (kind === 'skill') await refresh();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const loadSkill = (item: PiSkill) => {
    setSkill({
      name: item.name,
      description: item.description,
      instructions: item.instructions,
      disableModelInvocation: item.disableModelInvocation
    });
    setError(null);
    setNotice(null);
  };

  const loadMcp = (item: PiMcpServer) => {
    setMcp({
      name: item.name,
      transport: item.transport === 'streamable-http' ? 'http' : item.transport,
      command: item.command,
      args: item.args.join(' '),
      url: item.url,
      headers: JSON.stringify(item.headers, null, 2),
      env: JSON.stringify(item.env, null, 2),
      description: item.description,
      exposure: item.exposure,
      enabled: item.enabled,
      timeout: item.timeout == null ? '' : String(item.timeout)
    });
    setError(null);
    setNotice(null);
  };

  const onSaveSkill = () => {
    void mutate('skill', { ...skill }, `已保存 Skill「${skill.name}」`);
  };

  const onDeleteSkill = (name: string) => {
    if (!window.confirm(`删除 Skill「${name}」？`)) {
      return;
    }
    void mutate('skill', { name }, `已删除 Skill「${name}」`, true);
    if (skill.name === name) {
      setSkill(EMPTY_SKILL);
    }
  };

  const onSaveMcp = () => {
    void (async () => {
      setError(null);
      let payload: Record<string, unknown>;
      try {
        const transport = mcp.transport;
        payload = {
          name: mcp.name.trim(),
          transport,
          description: mcp.description.trim(),
          exposure: mcp.exposure,
          enabled: mcp.enabled,
          timeout: mcp.timeout.trim()
        };
        if (transport === 'stdio') {
          payload.command = mcp.command.trim();
          payload.args = mcp.args.trim() ? mcp.args.trim().split(/\s+/) : [];
          payload.env = parseMap(mcp.env, '环境变量');
        } else {
          payload.url = mcp.url.trim();
          payload.headers = parseMap(mcp.headers, '请求头');
        }
      } catch (err) {
        setError(String(err));
        return;
      }
      await mutate('mcp', payload, `已保存 MCP「${payload.name}」`);
    })();
  };

  const onDeleteMcp = (name: string) => {
    if (!window.confirm(`删除 MCP Server「${name}」？`)) {
      return;
    }
    void mutate('mcp', { name }, `已删除 MCP「${name}」`, true);
    if (mcp.name === name) {
      setMcp(EMPTY_MCP);
    }
  };

  const onAddPackage = () => {
    const source = packageSource.trim();
    if (!source) {
      return;
    }
    void mutate('plugin', { kind: 'package', source }, `已添加包「${source}」`).then(() => {
      setPackageSource('');
    });
  };

  const onAddExtension = () => {
    const source = extensionSource.trim();
    if (!source) {
      return;
    }
    void mutate('plugin', { kind: 'extension', source }, `已添加扩展「${source}」`).then(() => {
      setExtensionSource('');
    });
  };

  const onToggleBuiltin = (name: string, enabled: boolean) => {
    void mutate('plugin', { kind: 'builtin', name, enabled }, `已${enabled ? '启用' : '禁用'} ${name}`);
  };

  const onDeletePlugin = (kind: 'package' | 'extension', source: string) => {
    void mutate('plugin', { kind, source }, `已移除「${source}」`, true);
  };

  return (
    <div className="pi-rpc-config-body">
      {error && <div className="pi-rpc-error pi-rpc-config-error">{error}</div>}
      {notice && <div className="pi-rpc-config-ok">{notice}</div>}

      {section === 'skills' && (
        <>
          <h3>可用技能</h3>
          <p className="pi-rpc-hint">与输入框的 /skill 菜单同步，包含项目、全局和扩展提供的技能。</p>
          {commands.filter(c => c.name.startsWith('skill:')).map(c =>
            <details className="pi-skill" key={c.name}><summary>/{c.name}</summary>{c.description}</details>)}
          {!commands.some(c => c.name.startsWith('skill:')) && <p>当前没有可调用技能</p>}
          <h3>管理全局技能</h3>
          <div className="pi-rpc-hint pi-rpc-config-dir">
            Skills 位于 {resources?.agentDir || '...'}/skills/&lt;name&gt;/SKILL.md；
            对话中输入 /skill:&lt;name&gt; 可强制调用。
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">名称（小写字母、数字、连字符）</label>
            <input
              className="pi-rpc-input"
              value={skill.name}
              onChange={e => setSkill({ ...skill, name: e.target.value })}
              placeholder="pdf-tools"
            />
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">描述（决定模型何时加载）</label>
            <input
              className="pi-rpc-input"
              value={skill.description}
              onChange={e => setSkill({ ...skill, description: e.target.value })}
              placeholder="Extract text and tables from PDF files. Use when..."
            />
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">指令正文（SKILL.md）</label>
            <textarea
              className="pi-rpc-textarea"
              rows={7}
              value={skill.instructions}
              onChange={e => setSkill({ ...skill, instructions: e.target.value })}
            />
          </div>
          <label className="pi-rpc-config-check">
            <input
              type="checkbox"
              checked={skill.disableModelInvocation}
              onChange={e => setSkill({ ...skill, disableModelInvocation: e.target.checked })}
            />
            仅允许手动 /skill: 调用（禁止模型自动选择）
          </label>
          <div className="pi-rpc-inline-actions pi-rpc-config-actions">
            <button className="pi-rpc-button pi-rpc-primary" onClick={onSaveSkill} disabled={busy}>
              保存 Skill
            </button>
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">全局技能文件</label>
            {resources && resources.skills.length === 0 && (
              <div className="pi-rpc-hint">此目录暂无技能文件。</div>
            )}
            <div className="pi-rpc-provider-list">
              {(resources?.skills || []).map(item => (
                <div key={item.name} className="pi-rpc-provider">
                  <div className="pi-rpc-provider-main">
                    <strong>{item.name}</strong>
                    {item.disableModelInvocation && <span className="pi-rpc-tag">手动</span>}
                  </div>
                  <div className="pi-rpc-hint">{item.description || '（无描述）'}</div>
                  <div className="pi-rpc-inline-actions">
                    <button className="pi-rpc-link" onClick={() => loadSkill(item)}>编辑</button>
                    <button
                      className="pi-rpc-link pi-rpc-danger"
                      onClick={() => onDeleteSkill(item.name)}
                    >
                      删除
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}

      {section === 'mcp' && (
        <>
          <div className="pi-rpc-hint pi-rpc-config-dir">
            MCP 配置位于 {resources?.agentDir || '...'}/mcp.json，支持 stdio 与 streamable HTTP。
            密钥留空即保留原值；修改后自动重启 pi。
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">Server 名称</label>
            <input
              className="pi-rpc-input"
              value={mcp.name}
              onChange={e => setMcp({ ...mcp, name: e.target.value })}
              placeholder="filesystem / docs"
            />
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">传输方式</label>
            <select
              className="pi-rpc-select"
              value={mcp.transport}
              onChange={e => setMcp({ ...mcp, transport: e.target.value })}
            >
              <option value="stdio">stdio（本地命令）</option>
              <option value="http">streamable HTTP（远程端点）</option>
            </select>
          </div>
          {mcp.transport === 'stdio' ? (
            <>
              <div className="pi-rpc-config-section">
                <label className="pi-rpc-field-label">命令</label>
                <input
                  className="pi-rpc-input"
                  value={mcp.command}
                  onChange={e => setMcp({ ...mcp, command: e.target.value })}
                  placeholder="npx / uvx / python"
                />
              </div>
              <div className="pi-rpc-config-section">
                <label className="pi-rpc-field-label">参数（空格分隔）</label>
                <input
                  className="pi-rpc-input"
                  value={mcp.args}
                  onChange={e => setMcp({ ...mcp, args: e.target.value })}
                  placeholder="-y @modelcontextprotocol/server-filesystem ."
                />
              </div>
              <div className="pi-rpc-config-section">
                <label className="pi-rpc-field-label">环境变量（JSON 对象，可选）</label>
                <textarea
                  className="pi-rpc-textarea"
                  rows={3}
                  value={mcp.env}
                  onChange={e => setMcp({ ...mcp, env: e.target.value })}
                  placeholder='{"API_KEY": "$TOKEN"}'
                />
              </div>
            </>
          ) : (
            <>
              <div className="pi-rpc-config-section">
                <label className="pi-rpc-field-label">URL</label>
                <input
                  className="pi-rpc-input"
                  value={mcp.url}
                  onChange={e => setMcp({ ...mcp, url: e.target.value })}
                  placeholder="https://mcp.example.com/mcp"
                />
              </div>
              <div className="pi-rpc-config-section">
                <label className="pi-rpc-field-label">请求头（JSON 对象，可选）</label>
                <textarea
                  className="pi-rpc-textarea"
                  rows={3}
                  value={mcp.headers}
                  onChange={e => setMcp({ ...mcp, headers: e.target.value })}
                  placeholder='{"Authorization": "Bearer ${TOKEN}"}'
                />
              </div>
            </>
          )}
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">描述（可选）</label>
            <input
              className="pi-rpc-input"
              value={mcp.description}
              onChange={e => setMcp({ ...mcp, description: e.target.value })}
            />
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">工具暴露方式</label>
            <select
              className="pi-rpc-select"
              value={mcp.exposure}
              onChange={e => setMcp({ ...mcp, exposure: e.target.value })}
            >
              <option value="codemode">codemode（默认）</option>
              <option value="deferred">deferred（按需搜索）</option>
              <option value="direct">direct（直接声明给模型）</option>
              <option value="hidden">hidden（禁用工具）</option>
            </select>
          </div>
          <label className="pi-rpc-config-check">
            <input
              type="checkbox"
              checked={mcp.enabled}
              onChange={e => setMcp({ ...mcp, enabled: e.target.checked })}
            />
            启用该 Server
          </label>
          <div className="pi-rpc-inline-actions pi-rpc-config-actions">
            <button className="pi-rpc-button pi-rpc-primary" onClick={onSaveMcp} disabled={busy}>
              保存 MCP
            </button>
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">已配置 MCP Servers</label>
            {resources && resources.mcp.length === 0 && (
              <div className="pi-rpc-hint">尚未配置 MCP Server。</div>
            )}
            <div className="pi-rpc-provider-list">
              {(resources?.mcp || []).map(item => (
                <div key={item.name} className="pi-rpc-provider">
                  <div className="pi-rpc-provider-main">
                    <strong>{item.name}</strong>
                    <span className="pi-rpc-tag">{item.transport}</span>
                    <span className="pi-rpc-tag">{item.exposure}</span>
                    {!item.enabled && <span className="pi-rpc-tag">已禁用</span>}
                  </div>
                  <div className="pi-rpc-hint">
                    {item.transport === 'stdio'
                      ? [item.command, ...item.args].join(' ')
                      : item.url}
                  </div>
                  {item.description && <div className="pi-rpc-hint">{item.description}</div>}
                  <div className="pi-rpc-inline-actions">
                    <button className="pi-rpc-link" onClick={() => loadMcp(item)}>编辑</button>
                    <button className="pi-rpc-link pi-rpc-danger" onClick={() => onDeleteMcp(item.name)}>
                      删除
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}

      {section === 'plugins' && (
        <>
          <div className="pi-rpc-hint pi-rpc-config-dir">
            插件声明位于 {resources?.agentDir || '...'}/settings.json；
            pi 会自动扫描 {resources?.agentDir || '...'}/extensions/。
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">内置扩展</label>
            <div className="pi-rpc-provider-list">
              {(resources?.plugins.builtins || []).map(item => (
                <label key={item.name} className="pi-rpc-config-check">
                  <input
                    type="checkbox"
                    checked={item.enabled}
                    disabled={busy}
                    onChange={e => onToggleBuiltin(item.name, e.target.checked)}
                  />
                  {item.name}
                </label>
              ))}
            </div>
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">安装包（npm: / git: / https:// / 本地路径）</label>
            <div className="pi-rpc-inline-actions">
              <input
                className="pi-rpc-input"
                value={packageSource}
                onChange={e => setPackageSource(e.target.value)}
                placeholder="npm:@example/pi-tools@1.0.0"
              />
              <button className="pi-rpc-button pi-rpc-primary" onClick={onAddPackage} disabled={busy}>
                添加
              </button>
            </div>
            <div className="pi-rpc-provider-list">
              {(resources?.plugins.packages || []).map((pkg, index) => {
                const source = typeof pkg === 'string' ? pkg : String((pkg as { source?: unknown })?.source ?? '');
                return (
                  <div key={`${source}-${index}`} className="pi-rpc-provider">
                    <div className="pi-rpc-provider-main"><strong>{source}</strong></div>
                    <button
                      className="pi-rpc-link pi-rpc-danger"
                      onClick={() => onDeletePlugin('package', source)}
                    >
                      移除
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
          <div className="pi-rpc-config-section">
            <label className="pi-rpc-field-label">扩展路径（相对 agent 目录）</label>
            <div className="pi-rpc-inline-actions">
              <input
                className="pi-rpc-input"
                value={extensionSource}
                onChange={e => setExtensionSource(e.target.value)}
                placeholder="extensions/review.ts"
              />
              <button className="pi-rpc-button pi-rpc-primary" onClick={onAddExtension} disabled={busy}>
                添加
              </button>
            </div>
            <div className="pi-rpc-provider-list">
              {(resources?.plugins.extensions || []).map((ext, index) => (
                <div key={`${ext}-${index}`} className="pi-rpc-provider">
                  <div className="pi-rpc-provider-main"><strong>{ext}</strong></div>
                  {!ext.startsWith('+builtin:') && !ext.startsWith('-builtin:') && (
                    <button
                      className="pi-rpc-link pi-rpc-danger"
                      onClick={() => onDeletePlugin('extension', ext)}
                    >
                      移除
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
          {resources && resources.plugins.discovered.length > 0 && (
            <div className="pi-rpc-config-section">
              <label className="pi-rpc-field-label">自动发现的扩展</label>
              {(resources.plugins.discovered || []).map(item => (
                <div key={item.path} className="pi-rpc-hint">{item.name} · {item.path}</div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
};

export default ResourcesPanel;

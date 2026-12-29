/**
 * Graphical configuration for pi model credentials and compatible endpoints.
 *
 * Secrets are written to <agent-dir>/auth.json (0600) and never echoed back to
 * the browser; the server returns only masked hints (****abcd).
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  PiConfigTestResult,
  PiConfigView,
  PiProviderConfig,
  PiRpcApi
} from './api';
import { ResourcesPanel, ResourcesSection } from './ResourcesPanel';

import { AgentSettings } from './AgentSettings';

type ConfigTab = 'model' | 'market' | 'rules' | ResourcesSection;

const TABS: { id: ConfigTab; label: string }[] = [
  { id: 'model', label: '模型凭据' },
  { id: 'skills', label: 'Skills' },
  { id: 'mcp', label: 'MCP' },
  { id: 'plugins', label: '插件' },
  { id: 'market', label: '插件市场' },
  { id: 'rules', label: '规则与上下文' }
];

interface Preset {
  label: string;
  providerId: string;
  api: string;
  baseUrl: string;
  custom: boolean;
}

const PRESETS: Preset[] = [
  { label: 'Anthropic（内置）', providerId: 'anthropic', api: 'anthropic-messages', baseUrl: '', custom: false },
  { label: 'OpenAI（内置）', providerId: 'openai', api: 'openai-completions', baseUrl: '', custom: false },
  { label: 'DeepSeek（内置）', providerId: 'deepseek', api: 'openai-completions', baseUrl: '', custom: false },
  { label: 'Google Gemini（内置）', providerId: 'google', api: 'google-generative-ai', baseUrl: '', custom: false },
  { label: 'OpenRouter（内置）', providerId: 'openrouter', api: 'openai-completions', baseUrl: '', custom: false },
  { label: 'Kimi（内置）', providerId: 'kimi', api: 'openai-completions', baseUrl: '', custom: false },
  { label: 'MiniMax（内置）', providerId: 'minimax', api: 'openai-completions', baseUrl: '', custom: false },
  { label: '自定义 OpenAI 兼容端点', providerId: 'custom-openai', api: 'openai-completions', baseUrl: '', custom: true },
  { label: '自定义 Anthropic 兼容端点', providerId: 'custom-anthropic', api: 'anthropic-messages', baseUrl: '', custom: true }
];

interface Props {
  api: PiRpcApi;
  onApplied: () => Promise<void> | void;
  onClose: () => void;
  embedded?: boolean;
}

export const ModelConfigPanel: React.FC<Props> = ({ api, onApplied, onClose, embedded = false }) => {
  const [config, setConfig] = useState<PiConfigView | null>(null);
  const [preset, setPreset] = useState('自定义 OpenAI 兼容端点');
  const [providerId, setProviderId] = useState('custom-openai');
  const [apiType, setApiType] = useState('openai-completions');
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [reasoning, setReasoning] = useState<Record<string, boolean>>({});
  const [models, setModels] = useState('');
  const [setDefault, setSetDefault] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<PiConfigTestResult | null>(null);
  const [tab, setTab] = useState<ConfigTab>('model');
  const scroll = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    const view = await api.getConfig();
    setConfig(view);
    return view;
  }, [api]);

  useEffect(() => {
    void refresh().catch(err => setError(String(err)));
  }, [refresh]);

  const applyPreset = (label: string) => {
    const found = PRESETS.find(item => item.label === label);
    if (!found) {
      return;
    }
    setPreset(label);
    setProviderId(found.providerId);
    setApiType(found.api);
    setBaseUrl(found.baseUrl);
    setApiKey('');
    setModels('');
    setReasoning({});
    setTestResult(null);
    setNotice(null);
    setError(null);
  };

  const loadProvider = (provider: PiProviderConfig) => {
    const matched = PRESETS.find(item => item.providerId === provider.id && item.api === provider.api);
    scroll.current?.scrollTo(0, 0);
    setPreset(matched ? matched.label : '自定义 OpenAI 兼容端点');
    setProviderId(provider.id);
    setApiType(provider.api || 'openai-completions');
    setBaseUrl(provider.baseUrl || '');
    setApiKey('');
    setReasoning(provider.reasoning || {});
    setModels(provider.models.join(', '));
    setTestResult(null);
    setNotice(null);
    setError(null);
  };

  const buildPayload = (): Record<string, unknown> => {
    const selected = PRESETS.find(item => item.label === preset);
    return {
      providerId: providerId.trim(),
      api: apiType,
      baseUrl: baseUrl.trim(),
      apiKey: apiKey.trim() || undefined,
      models: models.trim(),
      reasoning,
      setDefault,
      custom: selected ? selected.custom : true
    };
  };

  const onTest = () => {
    void (async () => {
      setBusy(true);
      setError(null);
      setTestResult(null);
      try {
        const result = await api.testConfig(buildPayload());
        setTestResult(result);
      } catch (err) {
        setError(String(err));
      } finally {
        setBusy(false);
      }
    })();
  };

  const onSave = () => {
    void (async () => {
      setBusy(true);
      setError(null);
      setNotice(null);
      try {
        const view = await api.saveConfig(buildPayload());
        setConfig(view);
        setApiKey('');
        setNotice('已保存并重启 pi 进程，模型配置已生效。');
        await onApplied();
      } catch (err) {
        setError(String(err));
      } finally {
        setBusy(false);
      }
    })();
  };

  const onDelete = (provider: PiProviderConfig) => {
    if (!window.confirm(`删除 provider「${provider.id}」的凭据与端点配置？`)) {
      return;
    }
    void (async () => {
      setBusy(true);
      setError(null);
      try {
        const view = await api.deleteConfig(provider.id);
        setConfig(view);
        setNotice(`已删除 ${provider.id} 并重启 pi 进程。`);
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
          <span className="pi-rpc-title">Pi 配置中心</span>
          <button className="pi-rpc-link" onClick={onClose} title="返回对话">
            返回
          </button>
        </div>
      )}
      <div className="pi-rpc-config-tabs pi-scope pi-settings-tabs" aria-label="配置分类" role="group">
        {TABS.map(item => (
          <button
            key={item.id}
            aria-pressed={tab === item.id}
            title={item.id === 'rules' ? '系统规则、自动重试与上下文压缩' : item.label}
            onClick={() => {
              scroll.current?.scrollTo(0, 0);
              setTab(item.id);
            }}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div className="pi-settings-scroll" ref={scroll}>
        {['market','plugins','mcp'].includes(tab) && <div className="pi-rpc-hint pi-settings-warning">
          安全策略已停用 MCP 与第三方扩展的自动加载。配置会保留，手动安装仍可能执行第三方代码。
        </div>}
        {tab === 'market' || tab === 'rules' ? (
          <AgentSettings key={tab} api={api} market={tab === 'market'} onApplied={onApplied} />
        ) : tab !== 'model' ? (
          <ResourcesPanel api={api} section={tab} onApplied={onApplied} />
        ) : (
          <div className="pi-rpc-config-body">
            {config && (
              <div className="pi-model-summary">
                <span>默认模型</span>
                <strong>{[config.defaults.defaultProvider, config.defaults.defaultModel].filter(Boolean).join(' / ') || '未设置'}</strong>
                <details><summary>配置目录</summary>{config.agentDir}</details>
              </div>
            )}

            <h3>模型连接</h3>
            <div className="pi-model-fields">
              <label className="pi-rpc-config-section">
                <span className="pi-rpc-field-label">服务商预设</span>
                <select
                  className="pi-rpc-select"
                  value={preset}
                  onChange={e => applyPreset(e.target.value)}
                >
                  {PRESETS.map(item => (
                    <option key={item.label} value={item.label}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="pi-rpc-config-section">
                <span className="pi-rpc-field-label">服务商 ID</span>
                <input
                  className="pi-rpc-input"
                  value={providerId}
                  onChange={e => { setProviderId(e.target.value); setReasoning({}); }}
                  placeholder="anthropic / openai / my-endpoint"
                />
              </label>

              <label className="pi-rpc-config-section">
                <span className="pi-rpc-field-label">API 类型</span>
                <select
                  className="pi-rpc-select"
                  value={apiType}
                  onChange={e => setApiType(e.target.value)}
                >
                  <option value="openai-completions">openai-completions（OpenAI / vLLM / Ollama）</option>
                  <option value="anthropic-messages">anthropic-messages</option>
                  <option value="openai-responses">openai-responses</option>
                  <option value="google-generative-ai">google-generative-ai</option>
                </select>
              </label>

              <label className="pi-rpc-config-section">
                <span className="pi-rpc-field-label">Base URL（自定义端点必填）</span>
                <input
                  className="pi-rpc-input"
                  value={baseUrl}
                  onChange={e => setBaseUrl(e.target.value)}
                  placeholder="https://your-endpoint.example.com/v1"
                />
              </label>

              <label className="pi-rpc-config-section">
                <span className="pi-rpc-field-label">API Key（留空保留原密钥）</span>
                <input
                  className="pi-rpc-input"
                  type="password"
                  value={apiKey}
                  onChange={e => setApiKey(e.target.value)}
                  placeholder="sk-... 或 $ENV_VAR"
                  autoComplete="off"
                />
              </label>

              <label className="pi-rpc-config-section">
                <span className="pi-rpc-field-label">模型 ID（自定义端点必填）</span>
                <input
                  className="pi-rpc-input"
                  value={models}
                  onChange={e => setModels(e.target.value)}
                  placeholder="多个模型用逗号分隔"
                />
              </label>
            </div>
            {models.trim() && <div className="pi-rpc-config-section">
              <span className="pi-rpc-field-label">模型思考能力</span>
              {Array.from(new Set(models.split(/[,;\s]+/).filter(Boolean))).map(id =>
                <label className="pi-rpc-config-check" key={id}>
                  <select className="pi-rpc-select" aria-label={id + ' 思考能力'}
                    value={Object.prototype.hasOwnProperty.call(reasoning, id) ? String(reasoning[id]) : ''}
                    onChange={e => setReasoning({...reasoning, [id]: e.target.value === 'true'})}>
                    {!Object.prototype.hasOwnProperty.call(reasoning, id) && <option value="">自动识别</option>}
                    <option value="true">支持思考</option>
                    <option value="false">不支持思考</option>
                  </select>
                  {id}
                </label>)}
              <span className="pi-rpc-hint">保存时自动检测本机 Ollama（11434）。其他端点请按模型能力设置。实际强度由服务商决定。</span>
            </div>}
            <label className="pi-rpc-config-check">
              <input
                type="checkbox"
                checked={setDefault}
                onChange={e => setSetDefault(e.target.checked)}
              />
              设为新会话默认模型
            </label>

            <div className="pi-rpc-inline-actions pi-rpc-config-actions">
              <button
                className="pi-rpc-button"
                onClick={onTest}
                disabled={busy || !providerId.trim()}
                title="发送最小请求验证端点与密钥，不落盘"
              >
                测试连接
              </button>
              <button
                className="pi-rpc-button pi-rpc-primary"
                onClick={onSave}
                disabled={busy || !providerId.trim()}
              >
                保存并应用
              </button>
            </div>

            {testResult && (
              <div className={`pi-rpc-config-test ${testResult.ok ? 'pi-rpc-config-ok' : 'pi-rpc-config-fail'}`}>
                {testResult.ok ? '✓ ' : '✗ '}
                {testResult.message}
              </div>
            )}
            {notice && <div className="pi-rpc-config-ok">{notice}</div>}
            {error && <div className="pi-rpc-error pi-rpc-config-error">{error}</div>}

            <div className="pi-rpc-config-section">
              <h3>已配置的服务商</h3>
              {config && config.providers.length === 0 && (
                <div className="pi-rpc-hint">尚未配置服务商。</div>
              )}
              <div className="pi-rpc-provider-list">
                {(config?.providers || []).map(provider => (
                  <div key={provider.id} className="pi-rpc-provider">
                    <div className="pi-rpc-provider-main">
                      <strong>{provider.id}</strong>
                      {provider.apiKeyHint && (
                        <span className="pi-rpc-hint"> key: {provider.apiKeyHint}</span>
                      )}
                    </div>
                    {provider.baseUrl && (
                      <div className="pi-rpc-hint">{provider.baseUrl} · {provider.api || 'openai-completions'}</div>
                    )}
                    {provider.models.length > 0 && (
                      <div className="pi-rpc-hint">模型：{provider.models.join(', ')}</div>
                    )}
                    <div className="pi-rpc-inline-actions">
                      <button className="pi-rpc-link" onClick={() => loadProvider(provider)}>
                        编辑
                      </button>
                      <button className="pi-rpc-link pi-rpc-danger" onClick={() => onDelete(provider)}>
                        删除
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export default ModelConfigPanel;

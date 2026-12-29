import React, { useEffect, useState } from 'react';
import { MarketPackage, PiRpcApi, Preferences } from './api';

interface Props {
  api: PiRpcApi;
  market: boolean;
  onApplied: () => Promise<void> | void;
}

export function AgentSettings({ api, market, onApplied }: Props) {
  const [scope, setScope] = useState('global');
  const [view, setView] = useState<Preferences>();
  const [retry, setRetry] = useState<Preferences['retry']>();
  const [rules, setRules] = useState('');
  const [query, setQuery] = useState('');
  const [packages, setPackages] = useState<MarketPackage[]>([]);
  const [auto, setAuto] = useState(false);
  const [model, setModel] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = async (change?: Record<string, unknown>) => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const data = await api.preferences(scope, market && !change ? query : undefined, change);
      setView(data);
      if (data.results) setPackages(data.results);
      if (!change || change.action === 'rules') setRules(data.rules);
      if (!change || change.action === 'retry') setRetry(data.retry);
      if (change) {
        await onApplied();
        setNotice(scope === 'global' ? '已应用，Pi 已重新加载。' : '项目配置已保存，实际加载取决于 Pi 信任设置。');
      }
      if (!market) {
        const state = await api.command<{ autoCompactionEnabled: boolean; model?: { id: string } }>({type: 'get_state'});
        setAuto(state.autoCompactionEnabled);
        setModel(state.model?.id || '');
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => { void load(); }, [scope]);

  const changePackage = (source: string, remove: boolean) => {
    const message = remove ? '确认移除 ' + source + '？' :
      '安装 ' + source + '？第三方代码可访问工作区并执行命令。请先核实来源。';
    if (window.confirm(message)) void load({ action: remove ? 'remove' : 'install', source });
  };

  return <div className="pi-rpc-config-body pi-preferences">
    <h3>{market ? '插件市场' : '规则与上下文'}</h3>
    <div className="pi-scope">
      {['global','project'].map(key => <button key={key} aria-pressed={scope === key}
        disabled={busy} onClick={() => {
          if (scope === key) return;
          if (view && rules !== view.rules && !window.confirm('放弃尚未保存的规则？')) return;
          setView(undefined);
          setScope(key);
        }}>{key === 'global' ? '全局' : '当前项目'}</button>)}
    </div>
    <small>{view?.path}/{market ? 'settings.json' : 'APPEND_SYSTEM.md'}</small>
    {error && <div role="alert" className="pi-rpc-error">{error}</div>}
    {busy && <p role="status">正在处理…</p>}
    {notice && <p role="status">{notice}</p>}
    {market ? <>
      <p>来自 npm 的 pi-package 社区包，兼容性未经验证。</p>
      <form onSubmit={e => { e.preventDefault(); void load(); }}>
        <input className="pi-rpc-input" type="search" placeholder="搜索插件" value={query}
          onChange={e => setQuery(e.target.value)} />
        <button className="pi-rpc-button" disabled={busy}>搜索</button>
      </form>
      {view && <details className="pi-skill">
        <summary>已配置 · {view.packages.length}</summary>
        {view.packages.map(source => <div key={source}>{source}
          {/^npm:.+@\d/.test(source) && <button className="pi-rpc-link" disabled={busy}
            onClick={() => changePackage(source, true)}>移除</button>}
        </div>)}
      </details>}
      {!busy && !error && !packages.length && <p>未找到匹配的社区包</p>}
      <div className="pi-market">{packages.map(pkg => {
        const source = 'npm:' + pkg.name + '@' + pkg.version;
        const installed = view?.packages.find(p => p === 'npm:' + pkg.name || p.startsWith('npm:' + pkg.name + '@'));
        return <article key={pkg.name}>
          <strong>{pkg.name}</strong>
          <small>{pkg.version} · {pkg.author}</small>
          <p>{pkg.description}</p>
          <footer><a href={'https://www.npmjs.com/package/' + pkg.name} target="_blank" rel="noopener noreferrer">npm ↗</a>
            <button className="pi-rpc-button" disabled={busy || !!installed}
              onClick={() => changePackage(source, false)}>{installed ? '已配置' : '安装'}</button>
          </footer>
        </article>;
      })}</div>
    </> : <>
      <p>附加到 Pi 系统提示词，保留内置规则。受信任项目的规则文件优先，否则使用全局规则。</p>
      <textarea className="pi-rpc-input" aria-label="附加规则" rows={10} disabled={!view || busy}
        value={rules} onChange={e => setRules(e.target.value)} placeholder="例如，修改代码后运行相关测试，回复使用中文。" />
      <button className="pi-rpc-button pi-rpc-primary" disabled={busy || !view || rules === view.rules}
        onClick={() => void load({ action: 'rules', rules, original: view?.rules })}>保存规则</button>
      {retry && <>
        <h3>自动重试</h3>
        <label><input type="checkbox" checked={retry.enabled}
          onChange={e => setRetry({...retry,enabled:e.target.checked})}/> 临时错误时指数退避</label>
        {(['maxRetries','baseDelayMs','maxAgentDelayMs'] as const).map(k => <label className="pi-retry" key={k}>
          {{maxRetries:'重试次数（0–12）',baseDelayMs:'初始间隔（毫秒）',maxAgentDelayMs:'最大间隔（毫秒）'}[k]}
          <input type="number" value={retry[k]} onChange={e => setRetry({...retry,[k]:Number(e.target.value)})}/>
        </label>)}
        <button className="pi-rpc-button" disabled={busy}
          onClick={() => void load({action:'retry',retry})}>保存重试策略</button>
      </>}
      <h3>自动压缩</h3>
      <p>当前生效状态 · {auto ? '已开启' : '已关闭'} · {model}</p>
      <p>开启时为当前模型预留 25% 窗口，保留最近约 25% 的对话。项目设置优先。</p>
      <button className="pi-rpc-button" disabled={busy || !view}
        onClick={() => void load({action: 'compaction', enabled: true})}>{auto ? '应用 75% 阈值' : '开启自动压缩'}</button>
      <button className="pi-rpc-button" disabled={busy || !view || !auto}
        onClick={() => void load({action: 'compaction', enabled: false})}>关闭</button>
    </>}
  </div>;
}

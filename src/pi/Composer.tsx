import React, { useEffect, useRef, useState } from 'react';
import { PiRpcApi } from './api';
import { SessionControls, SessionWorkspaceProps } from './SessionWorkspace';

export interface Attachment {
  name: string;
  text?: string;
  image?: { type: 'image'; mimeType: string; data: string };
}

export function promptWithFiles(text: string, files: Attachment[]) {
  const body = text || '请分析所附内容。';
  return body + files.filter(f => !f.image).map(f =>
    '\n\n附件 ' + JSON.stringify(f.name) + '\n' + f.text
  ).join('');
}

const imageType = /^image\/(png|jpeg|webp|gif)$/;
async function readAttachment(file: File): Promise<Attachment> {
  if (imageType.test(file.type)) {
    if (file.size > 5 * 1024 * 1024) throw Error('图片不能超过 5 MB');
    const data = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(',')[1]);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
    return { name: file.name, image: { type: 'image', mimeType: file.type, data } };
  }
  if (file.size > 128 * 1024) throw Error('文本附件不能超过 128 KB');
  const text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
  if (text.includes('\0')) throw Error('不支持二进制文件');
  return { name: file.name, text };
}

interface Choice { name: string; description: string; dir?: boolean }
interface Props {
  api: PiRpcApi;
  session: SessionWorkspaceProps;
  editor: React.RefObject<HTMLTextAreaElement>;
  input: string;
  setInput: (text: string) => void;
  files: Attachment[];
  setFiles: React.Dispatch<React.SetStateAction<Attachment[]>>;
  send: () => void;
  busy: boolean;
  abort: () => Promise<void>;
  actions: Record<string, { description: string; run: () => void }>;
}

export function Composer({ api, session, editor, input, setInput, files, setFiles, send, busy, abort, actions }: Props) {
  const picker = useRef<HTMLInputElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [cursor, setCursor] = useState(-1);
  const [choices, setChoices] = useState<Choice[]>([]);
  const [selected, setSelected] = useState(0);
  const [notice, setNotice] = useState('');
  const [reading, setReading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const before = cursor < 0 ? '' : input.slice(0, cursor);
  const trigger = before.match(/(?:^|\s)(@[^\s@]*)$/)?.[1] || before.match(/^\/[^\s/]*$/)?.[0];
  const slash = trigger?.startsWith('/');
  const local = useRef(actions);
  local.current = actions;

  useEffect(() => {
    setSelected(0);
    setChoices([]);
    if (!trigger) return;
    let stale = false;
    const query = trigger.slice(1);
    const timer = window.setTimeout(async () => {
      try {
        let list: Choice[];
        if (slash) {
          const commands = await api.commands().catch(() => []);
          list = Object.entries(local.current).map(([name, a]) =>
            ({ name, description: a.description })).concat(commands.filter(c => !Object.hasOwnProperty.call(local.current, c.name)));
        } else {
          const dir = query.slice(0, query.lastIndexOf('/') + 1);
          const tree = await api.fileTree(dir, 1);
          list = tree.entries.map(e => ({ name: e.path, dir: e.type === 'dir',
            description: e.type === 'dir' ? '进入目录' : '引用文件' }));
        }
        if (!stale) setChoices(list.filter(c => c.name.toLowerCase().includes(query.toLowerCase())));
      } catch (err) {
        if (!stale) setNotice(String(err));
      }
    }, 90);
    return () => { stale = true; clearTimeout(timer); };
  }, [trigger, api, slash]);

  useEffect(() => {
    menu.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' });
  }, [selected]);

  const replace = (start: number, end: number, value: string) => {
    const pos = start + value.length;
    setInput(input.slice(0, start) + value + input.slice(end));
    setCursor(pos);
    requestAnimationFrame(() => {
      editor.current?.focus();
      editor.current?.setSelectionRange(pos, pos);
    });
  };

  const attach = async (list: FileList) => {
    if (reading || !list.length) return;
    setNotice('');
    setReading(true);
    try {
      if (files.length + list.length > 6) throw Error('一次最多添加 6 个附件');
      const added = await Promise.all(Array.from(list, readAttachment));
      setFiles(prev => [...prev, ...added]);
    } catch (err) {
      setNotice('添加失败，请选择 UTF-8 文本或 PNG、JPEG、WebP、GIF 图片。' + String(err));
    } finally {
      setReading(false);
    }
  };

  const choose = (choice: Choice) => {
    if (!trigger) return;
    const start = cursor - trigger.length;
    if (slash) {
      replace(start, cursor, '/' + choice.name + ' ');
    } else if (choice.dir) {
      replace(start, cursor, '@' + choice.name + '/');
    } else {
      const ref = /\s/.test(choice.name) ? JSON.stringify(choice.name) : choice.name;
      replace(start, cursor, '@' + ref + ' ');
    }
  };

  const submit = () => {
    if (reading || (!input.trim() && !files.length)) return;
    setCursor(-1);
    setNotice('');
    const name = input.trim().slice(1);
    if (input.startsWith('/') && Object.prototype.hasOwnProperty.call(actions, name)) {
      if (files.length) return setNotice('请先移除附件，再执行本地指令。');
      if (session.busy && ['new', 'compact'].includes(name)) return setNotice('请等待当前任务完成。');
      setInput('');
      actions[name].run();
      return;
    }
    send();
  };

  return (
    <div className={'pi-rpc-composer' + (dragging ? ' pi-drag' : '')}
      onDragOver={e => { e.preventDefault(); setDragging(true); }}
      onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false); }}
      onDrop={e => { e.preventDefault(); setDragging(false); void attach(e.dataTransfer.files); }}
      onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setCursor(-1); }}>
      {trigger && <div ref={menu} className="pi-choices" role="listbox">
        {!choices.length && <small>暂无匹配项</small>}
        {choices.map((choice, i) => <button key={choice.name} role="option" aria-selected={i === selected}
          onMouseDown={e => e.preventDefault()} onClick={() => choose(choice)}>
          <span>{slash ? '/' : choice.dir ? '▸ ' : '@'}{choice.name}</span><small>{choice.description}</small>
        </button>)}
      </div>}
      {notice && <div role="alert" className="pi-rpc-error">{notice} <button onClick={() => setNotice('')}>×</button></div>}
      {files.length > 0 && <div className="pi-attachments">{files.map((file, i) =>
        <button key={i} title={'移除 ' + file.name} onClick={() => setFiles(prev => prev.filter((_, j) => i !== j))}>
          {file.image && <img alt="" src={'data:' + file.image.mimeType + ';base64,' + file.image.data} />}
          <span>{file.name}</span> ×
        </button>)}</div>}
      <textarea ref={editor} aria-label="任务描述" value={input} rows={2}
        placeholder={dragging ? '放开以添加附件' : busy ? '继续追加任务…' : '描述任务，@ 引用文件，/ 使用指令'}
        onPaste={e => {
          if (e.clipboardData.files.length) {
            e.preventDefault();
            void attach(e.clipboardData.files);
          }
        }}
        onChange={e => { setInput(e.target.value); setCursor(e.target.selectionStart); }}
        onSelect={e => setCursor(e.currentTarget.selectionStart)}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return;
          if (trigger && e.key === 'Escape') {
            e.stopPropagation();
            setCursor(-1);
          } else if (trigger && choices.length && ['ArrowUp','ArrowDown','Tab','Enter'].includes(e.key)
            && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
            e.preventDefault();
            if (e.key === 'Enter' || e.key === 'Tab') choose(choices[selected]);
            else setSelected((selected + (e.key === 'ArrowUp' ? -1 : 1) + choices.length) % choices.length);
          } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            submit();
          }
        }} />
      <div className="pi-rpc-actions">
        <div className="pi-add">
          <input type="file" multiple hidden ref={picker} onChange={e => {
            if (e.target.files) void attach(e.target.files);
            e.target.value = '';
          }} />
          <button title="上传附件或粘贴图片" disabled={reading} onClick={() => picker.current?.click()}>＋</button>
          <button title="引用工作区文件" onClick={() => {
            const pos = editor.current?.selectionStart ?? input.length;
            replace(pos, editor.current?.selectionEnd ?? pos, pos && !/\s/.test(input[pos - 1]) ? ' @' : '@');
          }}>@</button>
          <button title="手工指令" onClick={() => replace(0, 0, '/')}>/</button>
        </div>
        <SessionControls {...session} />
        <button className="pi-rpc-button pi-rpc-primary" onClick={submit} title="Ctrl / ⌘ + Enter"
          disabled={reading || (!input.trim() && !files.length)}>{reading ? '读取中' : busy ? '追加' : '发送'}</button>
        {busy && <button className="pi-rpc-button" onClick={() => void abort()}>停止</button>}
      </div>
    </div>
  );
}

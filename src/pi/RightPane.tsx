import React, { useLayoutEffect, useRef, useState } from 'react';

const widthKey = 'pi-rpc:right-pane-width';

function savedWidth() {
  try {
    const value = Number(localStorage.getItem(widthKey));
    if (Number.isFinite(value) && value > 0) return value;
  } catch { /* Storage can be disabled in embedded JupyterLab. */ }
  return undefined;
}

export function RightPane({ hidden, children }: { hidden: boolean; children: React.ReactNode }) {
  const panel = useRef<HTMLElement>(null);
  const drag = useRef<{ id: number; x: number; start: number }>();
  const [available, setAvailable] = useState(0);
  const [preferred, setPreferred] = useState(savedWidth);

  useLayoutEffect(() => {
    const body = panel.current!.parentElement!;
    const measure = () => setAvailable(body.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(body);
    return () => observer.disconnect();
  }, []);

  // Preserve the user's preferred size while Jupyter resizes or hides this widget.
  const overlay = available <= 740;
  const max = Math.max(0, available - (overlay ? 8 : 320));
  const min = Math.min(288, max);
  const clamp = (size: number) => Math.round(Math.max(min, Math.min(size, max)));
  const initial = overlay ? Math.min(480, max) : Math.min(620, Math.max(380, available * 0.42));
  const width = clamp(preferred ?? initial);

  const commit = (size?: number) => {
    setPreferred(size);
    try {
      if (size === undefined) localStorage.removeItem(widthKey);
      else localStorage.setItem(widthKey, String(size));
    } catch { /* Keep the width for this widget even without storage. */ }
  };

  return <aside ref={panel} hidden={hidden} className="pi-app-right" style={{width}} data-overlay={overlay}>
    <div className="pi-pane-resize" role="separator" tabIndex={0}
      aria-label="调整右侧面板宽度" aria-orientation="vertical"
      aria-valuemin={min} aria-valuemax={max} aria-valuenow={width} aria-valuetext={width + ' 像素'}
      title="左右拖动调整宽度，双击恢复默认宽度"
      onPointerDown={e => {
        if (e.button !== 0 || !e.isPrimary) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = {id:e.pointerId, x:e.clientX, start:width};
      }}
      onPointerMove={e => {
        const d = drag.current;
        if (d?.id === e.pointerId) setPreferred(clamp(d.start + d.x - e.clientX));
      }}
      onLostPointerCapture={e => {
        if (drag.current?.id !== e.pointerId) return;
        drag.current = undefined;
        commit(preferred);
      }}
      onDoubleClick={() => commit()}
      onKeyDown={e => {
        const step = e.shiftKey ? 64 : 16;
        switch (e.key) {
          case 'ArrowLeft': commit(clamp(width + step)); break;
          case 'ArrowRight': commit(clamp(width - step)); break;
          case 'Home': commit(min); break;
          case 'End': commit(max); break;
          case 'Enter': commit(); break;
          default: return;
        }
        e.preventDefault();
        e.stopPropagation();
      }}
    />
    {children}
  </aside>;
}

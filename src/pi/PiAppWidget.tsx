/**
 * Main-area widget for the pi coding agent workspace.
 *
 * Opened from the JupyterLab Launcher (category "Other"). It hosts the same
 * PiRpcChat state machine as the sidebar, but renders the full three-pane
 * layout that mirrors a standalone coding-agent web UI.
 */

import { MainAreaWidget, ReactWidget } from '@jupyterlab/apputils';
import { PiRpcChat } from './PiPanel';

let widgetCounter = 0;

export function createPiAppWidget(): MainAreaWidget<ReactWidget> {
  const content = ReactWidget.create(<PiRpcChat layout="full" />);
  content.addClass('pi-app-content');

  const widget = new MainAreaWidget({ content });
  widget.id = `pi-rpc-app-${++widgetCounter}`;
  widget.title.label = 'Pi Coding Agent';
  widget.title.caption = 'Pi Coding Agent 工作台';
  widget.title.closable = true;
  widget.addClass('pi-app-widget');
  return widget;
}

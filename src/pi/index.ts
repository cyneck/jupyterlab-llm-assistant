/**
 * JupyterLab plugin exposing the pi coding agent.
 *
 * Single entry point: Launcher card under "Other" -> full main-area
 * three-pane workspace. The right sidebar has been removed; the PiRpcPanel
 * component remains exported for embedding elsewhere if needed.
 *
 * Independent of the LLM Assistant plugin: only shares the labextension
 * packaging scaffold so it can be split into its own package later.
 */

import {
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';
import { ICommandPalette, MainAreaWidget, ReactWidget } from '@jupyterlab/apputils';
import { ILauncher } from '@jupyterlab/launcher';
import { codeIcon } from '@jupyterlab/ui-components';
import { createPiAppWidget } from './PiAppWidget';

export const piRpcPlugin: JupyterFrontEndPlugin<void> = {
  id: 'jupyterlab-llm-assistant:pi-rpc',
  autoStart: true,
  optional: [ICommandPalette, ILauncher],
  activate: (
    app: JupyterFrontEnd,
    palette: ICommandPalette | null,
    launcher: ILauncher | null
  ): void => {
    // Main-area workspace opened from the Launcher. Reuse the widget while
    // it is alive so opening the card twice never creates duplicate tabs.
    let mainWidget: MainAreaWidget<ReactWidget> | null = null;
    const launchApp = 'pi-rpc:launch-app';
    app.commands.addCommand(launchApp, {
      label: 'Pi Coding Agent',
      caption: 'Open the Pi Coding Agent workspace',
      icon: codeIcon,
      execute: () => {
        if (!mainWidget || mainWidget.isDisposed) {
          mainWidget = createPiAppWidget();
          app.shell.add(mainWidget, 'main');
        }
        app.shell.activateById(mainWidget.id);
      }
    });

    if (launcher) {
      launcher.add({ command: launchApp, category: 'Other', rank: 1 });
    }
    if (palette) {
      palette.addItem({ command: launchApp, category: 'Pi Coding Agent' });
    }
  }
};

export { PiRpcPanel } from './PiPanel';
export { PiRpcChat } from './PiPanel';
export { createPiAppWidget } from './PiAppWidget';
export { PiRpcApi } from './api';
export default piRpcPlugin;

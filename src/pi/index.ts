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
  ILayoutRestorer,
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';
import {
  ICommandPalette,
  MainAreaWidget,
  ReactWidget,
  WidgetTracker
} from '@jupyterlab/apputils';
import { ILauncher } from '@jupyterlab/launcher';
import { codeIcon } from '@jupyterlab/ui-components';
import { createPiAppWidget } from './PiAppWidget';

export const piRpcPlugin: JupyterFrontEndPlugin<void> = {
  id: 'jupyterlab-llm-assistant:pi-rpc',
  autoStart: true,
  optional: [ICommandPalette, ILauncher, ILayoutRestorer],
  activate: (
    app: JupyterFrontEnd,
    palette: ICommandPalette | null,
    launcher: ILauncher | null,
    restorer: ILayoutRestorer | null
  ): void => {
    // Main-area workspace opened from the Launcher. Reuse the widget while
    // it is alive so opening the card twice never creates duplicate tabs.
    let mainWidget: MainAreaWidget<ReactWidget> | null = null;
    const tracker = new WidgetTracker<MainAreaWidget<ReactWidget>>({
      namespace: 'pi-rpc'
    });
    const launchApp = 'pi-rpc:launch-app';
    app.commands.addCommand(launchApp, {
      label: 'Pi Coding Agent',
      caption: 'Open the Pi Coding Agent workspace',
      icon: codeIcon,
      execute: async args => {
        const activate = args.activate !== false;
        if (!mainWidget || mainWidget.isDisposed) {
          mainWidget = createPiAppWidget();
          await tracker.add(mainWidget);
        }
        if (!mainWidget.isAttached) {
          app.shell.add(mainWidget, 'main', { activate });
        }
        if (activate) {
          app.shell.activateById(mainWidget.id);
        }
        return mainWidget;
      }
    });

    // Let the saved workspace decide which tab gets focus during reload.
    if (restorer) {
      void restorer.restore(tracker, {
        command: launchApp,
        args: () => ({ activate: false }),
        name: () => 'main'
      });
    }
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

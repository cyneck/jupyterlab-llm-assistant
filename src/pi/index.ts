/**
 * JupyterLab plugin exposing the pi coding agent sidebar panel.
 *
 * Independent of the LLM Assistant plugin: only shares the labextension
 * packaging scaffold so it can be split into its own package later.
 */

import {
  ILayoutRestorer,
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';
import { ICommandPalette } from '@jupyterlab/apputils';
import { codeIcon } from '@jupyterlab/ui-components';
import { PiRpcPanel } from './PiPanel';

export const piRpcPlugin: JupyterFrontEndPlugin<void> = {
  id: 'jupyterlab-llm-assistant:pi-rpc',
  autoStart: true,
  optional: [ICommandPalette, ILayoutRestorer],
  activate: (
    app: JupyterFrontEnd,
    palette: ICommandPalette | null,
    restorer: ILayoutRestorer | null
  ): void => {
    const panel = new PiRpcPanel();
    panel.id = 'pi-rpc-panel';
    panel.title.icon = codeIcon;
    panel.title.caption = 'Pi Coding Agent';

    app.shell.add(panel, 'right', { rank: 110 });
    if (restorer) {
      restorer.add(panel, 'pi-rpc-panel');
    }

    const command = 'pi-rpc:open';
    app.commands.addCommand(command, {
      label: 'Open Pi Coding Agent',
      icon: codeIcon,
      execute: () => app.shell.activateById(panel.id)
    });
    if (palette) {
      palette.addItem({ command, category: 'Pi Coding Agent' });
    }
  }
};

export { PiRpcPanel } from './PiPanel';
export { PiRpcApi } from './api';
export default piRpcPlugin;

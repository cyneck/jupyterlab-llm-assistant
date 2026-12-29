/**
 * JupyterLab LLM Assistant Extension
 *
 * Main entry point for the extension.
 *
 * This build ships the Pi Coding Agent workspace as the only UI: it is opened
 * from the JupyterLab Launcher (category "Other") in the main area. The LLM
 * Assistant sidebar plugin is intentionally not registered here. Its panel
 * and models stay in the source tree and are still exported below, so the
 * plugin can be re-enabled without touching the pi integration.
 */

import { piRpcPlugin } from './pi';

/**
 * Export plugins (Pi Coding Agent only)
 */
export default [piRpcPlugin];

export { piRpcPlugin, PiRpcPanel, PiRpcApi } from './pi';

/**
 * Export components and models for external use
 */
export { LLMAssistantPanel } from './widgets/LLMAssistantPanel';
export { ChatModel } from './models/chat';
export { SettingsModel } from './models/settings';
export { LLMApiService } from './services/api';
export type { LLMSettings, ChatMessage, ImageData } from './models/types';

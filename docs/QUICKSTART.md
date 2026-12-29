# 首次使用 Pi Coding Agent

先按[安装说明](../README.md)安装插件。在启动 Jupyter Server 的同一环境执行以下检查。

```bash
pi --version
jupyter labextension list
jupyter server extension list
```

确认 `jupyterlab-llm-assistant` 前端和 `pi_rpc` 后端均已启用。若后端被手动关闭，可运行 `jupyter server extension enable pi_rpc --sys-prefix` 后重启。

## 打开项目

在目标项目的根目录执行以下命令。

```bash
export PI_RPC_CWD="$PWD"
jupyter lab
```

未设置时，默认优先使用已存在的 `/opt/ml/code`，否则使用服务启动目录。普通非仓库目录会在初始化时建立本地 Git 元数据。请勿指向不希望纳入项目管理的共享目录。

在 Launcher 的 Other 分类中打开 **Pi Coding Agent**。如果提示找不到 pi，检查 Jupyter Server 进程的 PATH，尤其是通过 JupyterHub、系统服务或 Conda 启动的环境。

## 使用本地 Ollama

1. 确认 Jupyter Server 所在环境能访问 Ollama，并用 `ollama list` 确认已安装的模型 ID。
2. 在工作区「配置」中添加服务商 `ollama`，选择 `openai-completions`，填写兼容地址（同机通常为 `http://127.0.0.1:11434/v1`）和实际模型 ID。容器内的回环地址指向容器本身。
3. 保存配置，在主会话选择模型，先发送一条简单消息。需要工具调用时请选择支持工具的模型。
4. 在「安全」中配置只读目录。如需自动审批，打开「审批代理」并保存。可以跟随主模型，也可固定选择本地模型。

[团队协作](pi-team.md) · [安全策略与恢复](pi-safety.md)

## 调整思考级别

在「配置」中编辑服务商，检查每个模型的思考能力，再保存。已有的本机 Ollama 配置需要重新保存一次，插件会查询本机 11434 端口的模型能力。手动设置优先。使用远程服务时可手动选择「支持思考」。

会话栏只列出 Pi 返回的可用级别。只有一个级别时不可调节。浏览器按服务商和模型分别记忆选择。部分 Ollama 模型即使使用默认档也会思考，实际推理量由模型和服务商决定。

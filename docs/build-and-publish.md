# 测试、构建和发布

在项目根目录完成[环境准备](../README.md)。Node.js 依赖使用主分支的锁文件。

```bash
python -m pip install -e ".[test]" build twine
jlpm install --immutable
python tests/test_new_features.py
python tests/test_v070_workspace.py
python -m unittest discover -s tests -p 'test_*.py'
npm run build
npm run build:prod
jupyter labextension list
python -c "from jupyterlab_llm_assistant.serverextension import load_jupyter_server_extension"
```

前两个脚本保留旧的测试命令，分别验证服务注册和旧工作区升级。完整套件还覆盖 RPC、模型配置、工作树、队列、安全与自动审批。真实 Pi CLI 与模拟模型的流式测试见 `tests/e2e_pi_rpc.py`。

## 发布检查

1. 核对 PyPI 已有版本，更新 `package.json` 和 npm 锁文件中的项目版本。Python 构建从 Node 元数据取得版本。
2. 在干净工作区先执行生产构建，然后调用 `python -m build --outdir dist/release`，检查本次生成的 wheel 和源码包。避免将其他版本混入发布目录。
3. 运行 `python -m twine check --strict dist/release/*`，在独立环境安装 wheel，确认 Launcher、`/pi-rpc/status` 和会话可用，旧助手接口未注册。
4. 推送 main 会触发构建。正式发布由独立的发布操作触发。发布后比对 PyPI 与本地文件的 SHA-256。

# 优化说明

本包在原始源码基础上做了以下整理和优化：

1. 删除构建产物、exe、虚拟环境、Python 缓存和旧版备份文件。
2. 将默认模型从 `deepseek-chat` 更新为 `deepseek-v4-flash`。
3. 在 API 设置窗口中增加“测试连接”按钮，便于验证 API Key、模型和网络配置。
4. API Key、API URL、模型名称在调用前统一进行 `strip()`，降低复制换行或空格导致请求失败的概率。
5. 导出功能支持 TXT、Markdown 和 DOCX。
6. 新增正式 README、.gitignore 和 .env.example，方便上传 GitHub。
7. 简化打包脚本中的本地工程痕迹，统一可执行文件名称为 `AIPDFReader`。

建议上传 GitHub 前再次确认 `.env`、私人文档、输出结果和 exe 文件未被提交。

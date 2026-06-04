# AI-PDF

AI-PDF 是一个基于 Python 和 PyQt5 开发的桌面端文档阅读与 AI 翻译工具。它主要面向论文、技术文档、英文资料和长文档阅读场景，支持在阅读过程中进行划词翻译、页面翻译、全文翻译和速读摘要。

这个项目的目标不是做一个复杂的办公套件，而是提供一个轻量、直接、可本地运行的文档阅读工具，让用户在阅读 PDF、DOCX、TXT、Markdown、EPUB 等文件时，可以更方便地调用大模型完成翻译和摘要。

## 功能特点

* 支持 PDF、DOCX、TXT、Markdown、EPUB 等常见文档格式；
* 支持 PDF 阅读和页面渲染；
* 支持划词翻译，适合阅读英文论文和技术资料；
* 支持当前页翻译和全文翻译；
* 支持长文本自动分块，降低一次性输入过长导致的失败概率；
* 支持速读摘要，用于快速理解文档主要内容；
* 支持不同翻译风格和 Prompt 预设；
* 支持 DeepSeek 和 OpenAI-compatible API；
* 支持浅色/深色主题；
* 支持将翻译或摘要结果导出为 TXT、Markdown 或 DOCX；
* 支持使用 PyInstaller 打包为 Windows 桌面程序。

## 项目结构

```text
AI-PDF/
├── main.py
├── requirements.txt
├── .env.example
├── README.md
├── build.bat
├── build_with_tsinghua.bat
├── AIPDFReader.spec
├── resources/
│   └── app.ico
└── src/
    ├── __init__.py
    ├── document_io.py
    ├── reader_app.py
    └── translation_engines.py
```

其中：

* `main.py` 是程序入口；
* `src/reader_app.py` 负责桌面界面和主要交互逻辑；
* `src/document_io.py` 负责文档读取；
* `src/translation_engines.py` 负责模型调用、文本分块、翻译和摘要；
* `resources/` 存放图标等资源文件；
* `AIPDFReader.spec` 和 `build.bat` 用于打包 Windows 可执行程序。

## 安装运行

克隆项目：

```bash
git clone https://github.com/TianyuanYanmo/AI-PDF.git
cd AI-PDF
```

创建虚拟环境：

```bash
python -m venv .venv
```

Windows PowerShell 下激活虚拟环境：

```powershell
.venv\Scripts\Activate.ps1
```

安装依赖：

```bash
pip install -r requirements.txt
```

运行程序：

```bash
python main.py
```

## API 配置

项目使用大模型 API 完成翻译和摘要。你可以复制环境变量模板：

```bash
copy .env.example .env
```

然后在 `.env` 中填写自己的 API Key：

```text
DEEPSEEK_API_KEY=your_api_key_here
```

也可以在软件的 API 设置窗口中填写 API 地址、模型名称和 API Key。

请不要将 `.env`、真实 API Key 或个人配置文件上传到公开仓库。

## 常见使用方式

### 1. 阅读 PDF 并划词翻译

打开 PDF 文件后，在页面中选择需要理解的英文句子或术语，程序会将选中文本发送给模型，并在侧边栏显示翻译结果。

这个功能适合阅读英文论文、技术文档和产品手册。

### 2. 当前页翻译

如果只想理解当前页面内容，可以使用当前页翻译功能。程序会提取当前页文本并调用模型进行翻译。

### 3. 全文翻译

对于 TXT、DOCX、EPUB 或文本型 PDF，可以使用全文翻译功能。程序会对长文本进行分块处理，再逐段调用模型翻译，最后合并输出。

### 4. 速读摘要

对于较长文档，可以先使用速读摘要功能，让模型提炼文档的主题、关键内容和主要结论，帮助用户快速判断是否需要深入阅读。

## Prompt 风格

项目内置了多种翻译和阅读风格，例如：

* 通用忠实翻译；
* 学术技术文档翻译；
* 电子信息相关文档翻译；
* 法律/专利风格翻译；
* 文献直译与润色。

这些预设主要用于控制模型输出风格，减少每次重复编写 Prompt 的成本。用户也可以根据自己的阅读场景继续调整。

## 打包为 Windows 程序

项目提供了 PyInstaller 打包脚本：

```bash
build.bat
```

或者手动执行：

```bash
pyinstaller AIPDFReader.spec --clean --noconfirm
```

打包结果会生成在 `dist/` 目录下。

打包目录和生成的 `.exe` 文件不建议上传到 GitHub。

## 隐私说明

AI-PDF 是本地桌面工具，但翻译和摘要功能会将文本内容发送给你配置的大模型服务。因此，请谨慎处理包含隐私、未公开论文、合同、商业材料或敏感信息的文档。

公开仓库中不应包含：

* API Key；
* `.env`；
* 个人配置文件；
* 用户上传的 PDF / DOCX；
* 翻译输出结果；
* 打包生成的 `.exe` 文件；
* 虚拟环境和构建缓存。

## 当前限制

* PDF 解析主要适用于文本型 PDF，扫描版 PDF 暂不支持 OCR；
* 复杂排版、公式、表格和双栏论文可能无法完整保留结构；
* 翻译质量依赖所使用的模型和 Prompt；
* 全文翻译更适合文本内容处理，不保证完全还原原文档版式；
* 当前项目主要面向个人阅读和学习场景，暂不支持多人协作。

## 适用场景

AI-PDF 适合用于：

* 英文论文阅读；
* 技术文档阅读；
* 文献速读；
* 划词翻译；
* 长文档辅助翻译；
* 个人学习和科研资料整理；
* AI 桌面工具开发学习。

## License

本项目主要用于学习、个人效率工具开发和 AI 文档阅读场景探索。

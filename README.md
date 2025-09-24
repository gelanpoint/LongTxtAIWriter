# AI 交互系统

一个基于Python和PyQt5的多功能AI交互界面，支持多种AI模型和对话历史管理。

## 主要功能

- 🚀 多模型支持：GPT-4、Claude-3、Gemini Pro、DeepSeek等
- 💬 对话历史管理：记录和查看历史对话
- ⚙️ 参数配置：可调节温度、最大token数等模型参数,可以自行加入想要的预输入配置，可以设置ai一次性需要书写的次数，确保达到你需要的字数要求
- 🎨 科技感UI界面：暗色主题，现代化设计
- 📁 数据持久化：自动保存配置和对话历史

## 安装指南

1. 确保已安装Python 3.8+
2. 运行安装脚本：
   ```bash
   install_dependences.bat
   ```
3. 安装完成后，运行主程序：
   ```bash
   python main.py
   ```

## 使用说明

1. **模型选择**：在右侧面板选择AI模型
2. **参数设置**：
   - 温度：控制生成文本的随机性
   - 最大token数：限制生成文本长度
3. **对话交互**：
   - 在底部输入框输入问题
   - 点击"发送"按钮或按Enter键提交
4. **历史导航**：
   - 使用← →按钮浏览历史对话
   - 当前轮次显示在导航按钮中间

## 配置文件

- `config/api_config.yaml`: API密钥配置
- `config/base_config.yaml`: 基础模型配置
- `config/ui_settings.yaml`: 界面主题设置

## 项目结构

```
project/
├── api/            # API管理模块
├── config/         # 配置文件
├── function/       # 功能模块
├── history/        # 对话历史记录
├── logs/           # 系统日志
├── tests/          # 单元测试
├── ui/             # 用户界面
└── utils/          # 工具类
```

## 依赖项

- PyQt5
- PyYAML
- 其他依赖见requirements.txt

## 贡献指南

欢迎提交Issue和Pull Request

## 许可证

MIT License


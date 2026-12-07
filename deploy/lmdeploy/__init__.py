"""lmdeploy —— Windows → Android 一键部署工具。

模块划分：
    env      环境发现与体检
    build    Gradle 构建与 APK 元信息
    adb      adb 封装
    steps    步骤/流水线模型
    deployer 部署编排
    report   部署报告（Markdown + JSON）
    cli      命令行
    gui      桌面界面
"""

__version__ = "1.0.0"
__all__ = ["__version__"]

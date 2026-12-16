# GPU 组件第三方声明

本机测试组件包含 CPython 3.11、PaddlePaddle GPU 3.2.0、PaddleOCR 3.7.0、PaddleX 3.7.2 和 CUDA 12.6 推理依赖。独立组件锁定与此 Paddle wheel 编译目标一致的 cuDNN 9.9.0.52。Python 的许可位于组件的 `python/LICENSE.txt`。各 wheel 的许可和依赖元数据保留在 `python/site` 下的发行包元数据目录中。`build-inputs.json` 记录了原始输入的 SHA-256。

CUDA 运行库按 CUDA Toolkit 附录 A 和各组件的具体条款核查。cuDNN 使用独立许可。测试组件仅用于本机验收。正式分发前需逐一核对 wheel 内二进制的再分发范围、许可证和署名要求，并在面向最终用户的条款中落实供应商要求。

- [NVIDIA CUDA 12.6 EULA](https://docs.nvidia.com/cuda/archive/12.6.0/eula/index.html)
- [NVIDIA cuDNN 许可](https://docs.nvidia.com/cudnn/reference/eula/)
- [PaddleOCR 安装与运行依赖](https://www.paddleocr.ai/latest/en/version3.x/paddlepaddle_installation.html)

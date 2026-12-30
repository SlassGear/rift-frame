Rift Frame Windows 离线包

本文件夹带有 H3 运行环境、模型权重、tela 引擎、FFmpeg 组件和两个工坊。

使用方法：
先安装旁边的 Rift-Frame-….exe，打开后进入 设置 → H3 生成 → 离线包 → 导入离线包，
选择本文件夹。
- 「直接使用离线包里的模型」不占用额外空间，但不能删除或移走本文件夹。
- 「复制到模型文件夹」导入后可以删除本文件夹。

可选模型：不用参考动作和参考视频的话，可以在导入前删除下面的文件，不影响其他内容。
- 参考动作（约 6.6 GB）
  models/checkpoints/sdpose_wholebody_fp16.safetensors
  models/diffusion_models/rt_detr_v4-x-hgnet_fp16.safetensors
  models/model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors
- 参考视频（约 36 GB）
  models/diffusion_models/Minimax-h3_Singularity_ref2va_v1.3_int8.safetensors
  models/loras/minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors

其他 SG 工具可以导入同一个离线包，只取自己用得到的内容。
校验：SHA256SUMS.txt
许可：LICENSE、THIRD_PARTY.md、NOTICE 和 MiniMax-H3-LICENSE.txt。再次分享本文件夹时请一起保留。
SDPose MIT；RT-DETR Apache-2.0；FunControlNet 与 turbo LoRA 使用 MiniMax H3 社区许可；
Singularity Ref2VA 模型页标注 Apache-2.0，基于 MiniMax-H3。

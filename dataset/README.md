# 图像实验样本

本版采用 [Natural120-v1](natural120.json) 的 120 张独立实拍照片。24 张 Kodak PNG 与 [TensorFlow Flowers](https://www.tensorflow.org/tutorials/load_data/images) 中的 96 张 JPEG 分别保留原文件。花卉集包括 20 张雏菊、19 张蒲公英、19 张玫瑰、19 张向日葵、19 张郁金香。所选 JPEG 来自不同摄影者，遵循 [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/)。[署名与原图链接](flowers/credits.json)和各文件一起分发。清单记录文件和解码像素的 SHA-256。选择补充图片时用灰度 DCT 感知哈希过滤近似图，汉明距离小于 12 的候选跳过。此前的 kodak120.json 仅为旧裁片实验的历史清单。

复现导入时下载 [flower_photos.tgz](https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz)，在 Linux 下执行 `python3 course/import_photos.py /path/to/flower_photos.tgz`。网页样本顺序与统一清单一致。

本目录中的 PNG 可直接上传。第三方图片按各来源的使用说明提供。

- kodim01.png 至 kodim24.png 来自 [Kodak Lossless True Color Image Suite](https://r0k.us/graphics/kodak/)，保留原始 PNG。每张对应 96 个 64×64 图块。
- sipi-4.1.07.png 和 sipi-4.1.08.png 来自 [USC-SIPI Miscellaneous](https://sipi.usc.edu/database/database.php?volume=misc)，由原始 TIFF 转存为 RGB PNG。USC 将这两张糖豆照片列为可自由使用。见[来源说明](https://sipi.usc.edu/database/copyright.php)。
- 大图压力测试可从 [DIV2K 官方验证集](https://data.vision.ee.ethz.ch/cvl/DIV2K/DIV2K_valid_HR.zip) 解压 0801.png 和 0802.png 到本目录。官方限定学术研究用途，图片版权归原作者。见[数据集说明及论文引用](https://data.vision.ee.ethz.ch/cvl/DIV2K/)。

## 性能测试样本

共 94 张 PNG。每张各提交一次时，按 64×64 分块会产生 13,792 个任务。index.csv 列出每张图的尺寸、图块数和文件大小。新增的 USC-SIPI 样本包括 37 张航拍图（2.1、2.2、3.2 系列）、19 张纹理图（1.4、1.5 系列）、10 帧 motion 序列，以及 gray21.512 和 ruler.512 两张测试图。文件名保留原图编号，原始 TIFF 转存为 RGB PNG。各卷及使用说明见 [USC-SIPI](https://sipi.usc.edu/database/)。

测吞吐时将 IMAGE_LAB_DEMO_DELAY_MS 设为 0，固定提交顺序与工作进程数。分别记录每秒完成图块数、作业排队时间及端到端耗时。默认 64 MiB 运行镜像适合小批测试，全量运行前请准备独立的大容量镜像。

## 单图并行大图

公共图片库中的 `parallel-4096x3072.jpg` 和 `parallel-4096x4096.jpg` 是项目生成的多频干涉纹理、极坐标分辨率测试图。可运行 `python3 course/parallel_patterns.py` 重新生成。两张图独立于原有测试矩阵，不改变既有数据集的样本编号。

演示时从图片库选择一张原图，使用中值去噪。空闲的 CPU 自动分块路径会把横图拆成 12 × 9 共 108 块，把方图拆成 16 × 16 共 256 块，最多调度 8 个执行端。横图逐块显示结果，方图使用大图状态总览，点击图块可查看对应的处理结果。每次只提交一张图，所有图块最终合成为一张成品。资源保护、节能策略、已有负载和显式分块设置优先。上传同名图片不会触发该策略。

在「分块详情」核对参与执行端数、计算进程数和并发峰值。隔离计算时，每个图块可能启动独立的进程，累计出现的 PID 数与同时运行的进程数可以不同。

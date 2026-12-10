# 多用户并行图像系统的运行与评价

课堂演示从四个执行端开始。一张图片是一份作业，带有所有者、算子、优先级和入队时间。一个执行端同一时刻只接一个图块。afserver 决定下一块发给谁，Linux 内核负责运行执行进程。作业的最终结果是可以从自建 i-node 镜像导出、通过逐像素校验的 PNG。

## 为什么测这些负载

| 应用中的需求与来源 | 本项目可验证的对应问题 |
|---|---|
| Nextcloud 支持提前生成预览，用户也会在后台批次完成前打开图片。[Preview Generator](https://github.com/nextcloud/previewgenerator#preview-generator) | 两个用户共享执行端，普通批次已有积压时，后来提交的小图要等多久？优先处理小图让普通作业多等多久？ |
| Prov-GigaPath 使用约 13 亿个图块处理 171,189 张病理全切片。Xu 等，*Nature*，2024。[论文](https://doi.org/10.1038/s41586-024-07441-w) | 固定像素数和块数，只改变作业数。再固定输入而改变块长，分别估计作业管理和切块的成本。 |
| OMERO 按用户和组管理成像数据。Allan 等，*Nature Methods*，2012。[论文](https://doi.org/10.1038/nmeth.1896) · [私有组权限](https://omero.readthedocs.io/en/stable/sysadmins/server-permissions.html#group-permission-levels) | 两个普通用户上传同名图片后，各自读取像素正确的成品。检查一个用户能否通过另一个作业的编号读到图片。 |
| Pegasus 工作流保留已完成节点以支持故障后续跑。Deelman 等，*Future Generation Computer Systems*，2015。[论文](https://doi.org/10.1016/j.future.2014.10.008) | 比较一个计算进程失效后局部恢复与整图重跑，明确计数已保存的工作、额外计算以及另一个作业的等待。 |

应用资料用于说明场景。课设与上述平台的硬件、算法、规模和服务目标不同，本项目的性能结论来自同机、同输入的对照。

## 从哪里运行

依照[构建说明](README.md#在-linux-重现)将 `afserver`、`afrender`、`af-image-worker`、`af-image-fs` 放进 PATH。以下命令在仓库根目录执行。新建账户后，用 `python3 course/console_cluster.py --workers 4` 可启动演示。调度器在启动时确定可用执行端数，随后在空闲执行端间自动分配就绪块。每个用户和算子共用这一池执行端。固定数量能复演派发顺序和故障点，容量选择可用下方测试校准。

**Web 服务的语言分工。** Flask 接收 HTTP、管理首次设密和账户注册、调用 OpenCV 解码并投递 Afanasy 作业。凭据、会话、管理员权限以及读取清单时的所有权校验在 C++ `af-image-fs web` 完成；上传由原生入口校验参数和内容长度，将会话所有者写入镜像。旧账户与会话沿用原 SQLite 数据库，早期无所有者作业由管理员读取。每次网关调用会启动一个原生进程，这部分开销包含在客户端计时内。原生端口和同机运行目录遵循仓库原有的本地可信账号模型。

## 按问题选择实验

| 问题 | 固定项和对照 | 指标 |
|---|---|---|
| 作业粒度 | 总计 262,144 像素，64×64 分块，总计 64 块，比较 1×512²、4×256²、16×128² | 整批成品耗时、有效作业/s、有效 MPix/s |
| 并行度 | 固定输入、切块与调度，启动 1、2、4 个独立执行端。需要时显式加 8 | 相对一路的加速比与并行效率、按优先级的等待、采样 RSS 与 FD、镜像写锁等待 |
| 分块和缓存 | 一次只改一个因素。整图一次执行 / 固定块 / 上传入口的自适应块长。另比较 0 / 64 个缓存块 | 镜像清单实际边长、实际入队与提交块数、成品哈希、数据与元数据 pread、整批耗时 |
| 多用户优先级 | 两个普通账户独立登录，重叠上传同名文件，混合 PNG/JPEG、灰度/反色，FIFO 与严格优先级配对 | 每个用户及两类优先级的入队至首派、客户端开始上传至下载校验的总时长；四端运行后急件到达时的普通积压 |
| 流量上限 | 客户端按预先设定的时刻发起请求，逐档提高到达率，同一输入序列用于两种策略 | 每档两半窗口的实发、受理和校验完成率、就绪块与未校验作业积压；窗口外排空单列 |
| 故障与存储 | 同一进度与输入对照无故障、仅重算失败块、整图重跑。独立测试数据块、inode 耗尽及释放、备份和重启 | 额外执行块及像素、废弃提交、退出至成品、邻居作业周转、磁盘状态与最终像素 |

```bash
# 同输入、等块数的三档作业粒度
python3 course/workload_benchmark.py --study scheduling --rounds 5 \
  --case granularity-one --case granularity-four --case granularity-sixteen

# 默认比较 1/2/4 路，单个大型作业和多图突发各自配对
python3 course/workload_benchmark.py --study workers --worker-counts 1 2 4 --storage-metrics --rounds 5

# 阈值案例的初始边长 64 产生 143 块，自适应边长 128 产生 42 块
python3 course/workload_benchmark.py --study tiling --case tile-threshold --rounds 5
python3 course/workload_benchmark.py --study cache --cache-capacities 0 64 --rounds 5
python3 course/workload_benchmark.py --case mixed --case sustained --rounds 5

# 真实双会话，后到高优请求及开环阶梯是两种独立实验
python3 course/http_benchmark.py --rounds 5
python3 course/http_benchmark.py --rates 0.5 1 2 --stage-seconds 24 --rounds 5

# 三个故障组逐轮轮换先后顺序
python3 course/fault_ablation.py --rounds 5
```

每次启动都会打印独立证据目录。正式对照在相同主机上逐组运行，固定 CPU/线程预算、输入、初始镜像、算子、持久化承诺、计划到达和演示延时（0）。对照程序记录实际提交、队列、完成、失败与校验结果。用于比较阈值的独立图像为 769×641，含非整除边缘块。对照整图时单块边长受原生上限 1024 约束。

## 读数与验收

- **先核验有效性。** 全部结果逐像素比较；JPEG 以有损编码后重新解码的输入计算参考。原生事件按图块编号检查一次正式提交。两个 HTTP 用户交叉访问详情、事件、图块预览、下载，并验证各自列表。独立的存储测试核对空间耗尽后的回滚和释放后的重试。独立登录回归覆盖旧密码/会话、会话失效以及管理员权限。
- **把三种时间分开。** 入队至首派说明调度等待；入队至全部块提交并可导出说明服务端周转；客户端开始上传至下载并校验说明用户体验。批吞吐按同一窗口的有效像素计算。小样本同时给个数、逐轮值和中位数，分组少于 20 个观测时不计算 P95。
- **选择 worker 档位。** 在大图、多图突发和混合优先级下，对照吞吐、普通作业最久等待、高优首派、采样峰值 RSS 与写锁等待。如果两个档位满足同样的时限且吞吐接近，选资源占用较少的一档。当前配置在启动时生效。验证运行时自动扩缩容需要独立的波动负载、启动和缩容成本以及与最佳固定档同预算的对照。
- **读清数据来源。** 进程树按 100 ms 间隔采样，RSS 包括共享页；短命进程可能落在两次采样之间。存储计数反映镜像的用户态缓存与 pread 系统调用，底层 Linux 页缓存也可满足读取。锁日志在释放后写出。执行端忙碌比例按同一执行端的“真实进程启动到观测到退出”区间求并集，以总执行槽时间作分母。它含回收轮询等待，不能解释为 CPU 占用率。派发至启动、启动至退出、退出至提交按同一图块尝试和 PID 对齐。正式比较应给所有对照组使用相同观测设置。
- **吞吐边界允许未知。** 开环测试只在相邻速率出现跟得上与持续积压、且至少两轮重复同一区间时报告边界区间。观察档位不够、上传未跟上节奏或样本太少时，JSON 标记 `inconclusive`。单轮最大读数不能当成系统容量。
- **说明适用情形。** 故障注入点固定在目标图 9 个块中已有 8 块正式提交、第 9 块算完但尚未暂存时。无故障组在同一位置放行；局部恢复使用原生重派；整图组关闭旧作业重试，在看到失败后以新作业键完整重投。邻居作业在触发时提交。这组结果说明靠近完成时保存已提交块的收益。

每轮 JSON 保留原始证据，负载程序另导出逐作业 CSV。将本次运行打印的实际文件名交给报告程序，可生成可直接放进答辩材料的 Markdown。报告展示各轮原值，完整对照才绘制图形。

```bash
python3 course/evaluation_report.py \
  course-runtime/workload-*/workload-results.json \
  course-runtime/http-*/results.json \
  course-runtime/fault-ablation-*/fault-ablation.json \
  --output course-runtime/evaluation.md
```

[本分支的 Linux 实测](RESULTS.md) · [完整镜像、四进程、重启与备份的运行方法](README.md) · [既有 30 分钟混合负载记录](PROJECT_CONSTRAINTS.md)

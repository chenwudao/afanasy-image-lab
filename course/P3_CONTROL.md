# 资源配置、文件系统和运行架构

本版继续以 Linux 多进程 CPU 服务为主线。默认 CPU 后端，GPU 实验需要专门的构建与配置。已验证 HTTP 设置及迁移（已离线归档）、四用户负载（已离线归档） 和 CUDA 对照（已离线归档）。

## 使用方式

按 [构建说明](README.md)重新编译和配置 PATH。管理端、执行端、计算程序与文件系统命令必须一起更新，常驻计算进程的请求协议已增加后端字段。

```bash
IMAGE_LAB_BACKEND=cpu python3 course/console_cluster.py --demo --route auto --workers auto --cpu-cores auto
```

网页默认在 http://127.0.0.1:8080 。在新的演示库中管理员为 manager1，普通用户为 user1 至 user4，密码 123456。已有库不重置账号。正式库首次设置仍使用本机设置码。

### 管理员

1. 进入「设置 → 服务器资源」，每一项直接选择「自动」或具体值。未指定的字段沿用自动规则与默认值。所有项目选自动后启用节省资源、平衡、性能优先。保存后的自动调度使用 adaptive，未保存配置时遵循启动参数。
2. 可选 CPU 核心组、Worker 上限、计算进程、调度策略、提级阈值、在途作业、矩形网格或块边长、输出提交、无损 PNG、物理内存预算、单计算进程地址空间、用户解码预算、共享池及用户分额、块缓存、镜像容量、原图配额和 CUDA 缓冲区。手动 Worker 数量是常驻上限，系统仍按负载和剩余空间调节活跃槽位。减少时允许已派发任务结束。
3. 保存全局设置会短暂重启本服务实例，页面尝试自动重连。在途、待确认、暂停、验收任务或其他写请求未结束时返回 409，先处理这些作业再重新保存。保存申请返回 202，须查看重启后的状态。模式与显式参数写入私有存储的 resources.json，重启后优先使用。回到自动时复用当前镜像容量，避免意外缩容。
4. 物理内存软预算用于 PSS 监测、上传准入与并发调节。独立 systemd 用户单元可以按 [模板](imagenexus.service.example)设置 MemoryMax 与同值的 TILEFLOW_UNIT_MEMORY_MIB。仅当启动器是该单元主进程时可在上限内更改自身 memory.max。普通终端启动默认只设软预算。内核对 cgroup 计费范围还包括文件缓存。不会修改宿主机的交换分区和其他服务。
5. 虚拟内存选项是每个 CPU 计算进程的 RLIMIT_AS，包含程序、库和文件映射等虚拟地址空间。它与物理内存、Swap 和 disk.img 容量是不同指标。CUDA 驱动需要较大的地址空间，网页拒绝同时设置 CUDA 和该限制。
6. 改变磁盘容量时，启动器停止本实例子服务，用新的 inode 镜像逐文件迁移、校验结构和文件内容，再原子替换路径。旧镜像保存在同目录 disk-before-时间戳.img。失败则保留原配置和原镜像。需为旧副本和新镜像预留足够宿主磁盘空间。旧副本不会自动删除。
7. 「文件系统」展示整个主镜像的容量、检查点、已分配数据块、inode 和各用户占用。选用户后可以搜索文件名、展开作业检查原图、RGB、正式块、临时输出和成品。占用按实际分配块数 × 4096 计算，文件内容长度单独显示，首块为镜像内编号。作业目录提供只读快照，使用刷新按钮重新读取。活动内存、备份、账号数据库、调度目录及隔离验收镜像不计入主镜像容量。

在「目录与数据块」的根目录添加个人文件，选中文件后可校验、下载或确认删除。管理员可在「操作账户」中选择任一现有账号，为其添加、校验或删除文件。下载仅限本人。每个文件非空、最大 8 MiB，文件名最多 58 个 UTF-8 字节。文件内容和 32 字节 SHA-256 摘要一起保存在主镜像，计入所属账号上传额度。新增时保留在途作业的块预算，另留约 5% 的块和四分之一的 inode。写入回读通过后才发布检查点。下载和删除前再次核对长度和摘要，校验异常时保留文件，先检查镜像与备份。部署需重新构建并更新 `af-image-fs`。

「目录与数据块」根节点的操作面向当前选择的账号。展开具体目录后，操作面向该目录的所有者。个人文件根目录下可建一级子目录，只有空目录可删除。管理员可以向用户图片库添加 PNG 或 JPEG，或删除用户图片。管理员在「公共图片库」中也可增删图片。普通用户可查看、使用公共图片，不能更改公共库。其他系统文件只读。作业文件由系统维护。普通用户可重命名和删除自己的已结束作业，管理员还可管理其他用户已完成的作业。体验作业同样适用。运行中和暂停中的作业受保护。

管理员点击镜像文件时，服务校验快照世代和 inode 后返回块链。世代发生变化时请刷新用量。系统区单列，个人文件、作业、图片库和其余镜像文件按实际分配块数统计。账号用量包含该账号的作业、个人文件和个人图片库，公共图片不计入个人用量。

### 普通用户

所有账号都能更改显示名称、设置密码、生成恢复码、注销自己的账号。资源配置只由管理员维护。旧版的个人并发和分块偏好不再读取，浏览器和终端均遵循服务器配置。个人文件系统不返回其他用户、物理块号或 inode 编号。

终端与浏览器共用会话认证和权限检查。示例文件中只列显式覆盖项。用于命令行的 profile 必须先登录。

```bash
python3 course/image_cli.py --profile admin settings --system
python3 course/image_cli.py --profile admin storage
python3 course/image_cli.py --profile alice settings
python3 course/image_cli.py --profile alice storage
```

```json
{"mode":"manual","manual":{"cpu":4,"workers":6,"layout":"grid","cols":3,"rows":2,"memory":768,"virtual":512,"disk":128}}
```

上例为管理员配置。将 JSON 保存为 settings.json 后，执行 `python3 course/image_cli.py --profile admin settings --system --apply settings.json`。切回自动使用 `{"mode":"auto","goal":"balanced"}`。个人资料只接受 `{"display_name":"小陈"}`，执行 `python3 course/image_cli.py --profile alice settings --apply mine.json`。终端的 `password`、`recovery-code`、`reset-password 用户名`、`close-account` 与网页共享认证 API。密码和恢复码从交互输入读取。关闭账号不会自动删除作业，请先清理本人作业。原登录名保留为不可注册，防止历史作业误归属。

## P3 运行边界

| 层 | 职责 | 实现 |
|---|---|---|
| 调度内核 | 接收就绪候选、优先级和等待时间，返回派发决定，独立编译测试 | [dispatch_policy.h](../afanasy/src/image_lab/dispatch_policy.h) |
| 作业规划 | 合并服务器预算、用户偏好、离线参考表与实时状态，先保存决定后登记 | [placement.py](placement.py) |
| 运行时适配 | 原生 Job、Block、进程注册和控制协议，管理端与终端共享 API | [cluster_driver.py](cluster_driver.py) |
| 进程与提交 | 进程监督、常驻 CPU、尝试身份和不可变共享结果提交 | [supervisor.py](supervisor.py)、[后台提交器](../afanasy/src/server/image_writer.h) |
| 持久化 | 自研 inode 镜像、单事务清单、共享锁下的目录视图和离线迁移 | [inode_fs.cpp](../afanasy/src/image_lab/inode_fs.cpp)、[storage_view.py](storage_view.py) |
| 授权与配置 | 强类型校验、全局和个人权限、互斥配置切换 | [resource_api.py](resource_api.py)、[resource_settings.py](resource_settings.py) |

策略测试直接编译对课程调度内核的调用，无需启动原生服务。运行时仍依赖 afserver、afrender 和 Afanasy 的传输及任务生命周期。保留了课堂真实 PID、非抢占派发与单块恢复机制。课设验收建议固定四端及 2×2 网格，不要只展示整图。

### 离线恢复

```bash
python3 course/instance_snapshot.py save "$IMAGE_LAB_ROOT" "$HOME/tileflow-checkpoint"
python3 course/instance_snapshot.py restore "$HOME/tileflow-checkpoint" "$HOME/tileflow-restored"
IMAGE_LAB_ROOT="$HOME/tileflow-restored" python3 course/console_cluster.py --route auto
```

仅针对受信任、已停机、使用默认库位置的完整本地实例。目标必须是未使用的新路径，不能位于源目录内。锁定源目录后校验 CRC、SQLite 和 SHA-256，复制账号、作业、调度状态及配置；恢复时清空会话和邀请码，重新登录。保管好包含账号数据的私有备份。旧镜像副本和运行期控制标记不进入快照。已验证新目录启动后账号、一个已完成作业和结果哈希一致；未执行真实断电或跨主机灾难恢复。

## P1.6 CPU 持续负载复测

同一四用户到达表，4 个执行端、2 个逻辑 CPU、768 MiB 硬限制，4 人每 900 ms 同时提交，48 批。每条路径运行两轮，第二轮交换两组 CPU 掩码。切换 pipeline 同时影响提交方式、唤醒和允许的布局，所以本组只解释整条服务路径。768 份成品全部正确。

| 路径 | 平均完成 ms | 普通完成 P95 组均值 ms | 急件首派 P95 组均值 ms | 平均 CPU ms/张 | 两轮最高 MiB |
|---|---:|---:|---:|---:|---:|
| legacy | 349.6 | 603.1 | 225.4 | 132.1 | 229.6 |
| fast | 324.1 | 538.5 | 242.8 | 131.2 | 227.2 |

两组约 4.49 张/秒，受提交速率约束。fast 平均完成时间减少约 7.3%，急件首次派发 P95 约增加 17 ms。每轮只有 16 个急件，两轮结果不能证明稳定的尾延迟收益。

## P2 独立 GPU 实验

RTX 4060 Laptop，固定四个可见 CPU 核心组。取同一 Kodak 图像缩放为不同边长，使用相同 PNG 输入，常驻 CPU 整图、每块新建 CUDA 上下文、常驻 CUDA 和四端 2×2 CPU 四种路径各跑四次。首轮预热，取后三轮中位数，共 96 份成品全部正确。计算阶段从输入区域准备好到算子完成，GPU 包括主机与设备传输；端到端从上传到下载。四端 CPU 列为服务总时间，不能用各块均值作为整张图的计算时间。

| 边长 / 算子 | 单端 CPU 计算 ms | 常驻 GPU 计算 ms | CPU 整图总 ms | 独立 CUDA 总 ms | 常驻 GPU 总 ms | 四端 CPU 总 ms |
|---|---:|---:|---:|---:|---:|---:|
| 512 高斯 | 12.51 | 0.98 | 186 | 494 | 186 | 181 |
| 512 Sobel | 4.76 | 1.52 | 125 | 488 | 195 | 159 |
| 1024 高斯 | 51.12 | 2.33 | 314 | 594 | 276 | 288 |
| 1024 Sobel | 20.22 | 1.96 | 341 | 574 | 201 | 236 |
| 2048 高斯 | 196.41 | 20.09 | 880 | 1006 | 707 | 691 |
| 2048 Sobel | 74.23 | 18.59 | 618 | 1013 | 635 | 642 |

常驻模式复用一个计算子进程中的上下文、模块和一对设备缓冲，按需增长。每进程池预算只覆盖这两个缓冲，多个进程会分别占用显存，CUDA 上下文额外占用。每次计算同步复制完成后才归还缓冲。发生驱动错误时丢弃上下文，自动后端支持回退，强制 CUDA 报错进入原重试路径。当前不是跨进程全局显存池。小样本足以看到计算阶段收益，不支持将 GPU 设为所有服务器的默认后端。

```bash
# 先构建带 CUDA 的 worker 并将 image-filter.ptx 放在同目录
IMAGE_LAB_BACKEND=cuda python3 course/console_cluster.py --workers 1 --compute resident --gpu-pool-mib 64 --pipeline fast --grid 1x1
taskset -c 0,2,4,6 python3 course/gpu_lab.py course-runtime/gpu.json
```

## 验收

```bash
python3 -m unittest discover -s course -p 'test_*.py'
taskset -c 0,2,4,6 python3 course/resource_acceptance.py course-runtime/settings.json
python3 course/snapshot_check.py course-runtime/snapshot.json
python3 course/service_recovery_check.py resident --fast --resident --output course-runtime/recovery.json
python3 course/verify_acceptance.py
```

CPU 掩码按主机拓扑修改。资源验收在独立临时 user service 内设置并读取 memory.max，验证 768 → 512 → 768 MiB，CPU 4 → 2 → 4，三个执行端动态调节，单计算进程地址空间 512 MiB，磁盘 64 → 96 MiB 以及缩至 4 MiB 失败后的回滚。

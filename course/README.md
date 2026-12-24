# ImageNexus 部署与使用指南

[构建与启动](../README.md#快速启动) · [测试中心](#测试中心) · [T10–T14 核心实验与回放](STUDIO.md#t10t14-核心实验与回放) · [回放案例](cases/README.md)

## 在途急件管理

网页与终端共用同一份额度。用户用 `urgent` 查询当前占用、上限和最近申请，`request-urgent 6 --reason 批量交付` 申请总上限 6。管理员用 `manage-urgent` 查看账号与申请，`manage-urgent default --limit 4` 改默认值，`manage-urgent set --owner user1 --limit 6` 设置单独上限，`manage-urgent inherit --owner user1` 恢复默认。审批使用 `manage-urgent approve --id 1` 或 `manage-urgent reject --id 1`。以上子命令放在 `python3 course/image_cli.py --profile 账号` 后。

额度按整份作业计数。相同请求号的重试先对账再判断是否需要新名额。暂停仍保留急件资格，普通作业不占急件名额。管理端调整直接写入账号库，无需重启。每个账号只能有一份待处理申请。

**当前版本** 管理员在「设置 → 服务器资源」逐项选择自动或具体值，通过「文件系统」查看作业和账户的磁盘占用。[权限、参数、服务切换与恢复](P3_CONTROL.md)。下文留有历史实验的固定参数和操作方式。通过设置页保存过全局配置后，服务启动优先使用已保存的参数。

主路径为 Afanasy 的 afserver → 四个 afrender → C++ af-image-worker。每张图是一个原生 Job，只有一个 image_tile Block，每块是一条 Task。任务在原管理台可查询。Linux 验收脚本启动真实服务与执行端，再通过 Afanasy 原生客户端提交作业。

四个执行端是默认演示和集成验收配置，单个执行端同一时刻只跑一个块。课程原文、团队验收与实现参数的边界见[项目约束与后续验收](PROJECT_CONSTRAINTS.md)。演示启动器支持 `--workers N`。成对调整执行端、分块、缓存、真实 HTTP 流量或故障策略的命令见[实验说明](EVALUATION.md)。

## 选择服务器资源和分块

并行实验与恢复报告（已离线归档）给出了完整测量条件。重建 afserver、afrender、af-image-worker、af-image-fs 并使用同一版 Web 服务。以下是互斥的启动示例，任选一条在没有其他实例占用的目录和端口运行。

```bash
# 课堂展示，四个真实执行端，按 2×2 均分
IMAGE_LAB_BACKEND=cpu python3 course/console_cluster.py --demo --workers 4 --grid 2x2 --pipeline fast --compute resident
# 自动检测亲和性、配额和内存，按任务选布局
IMAGE_LAB_BACKEND=cpu python3 course/console_cluster.py --demo --cpu-cores auto --workers auto --route auto --goal balanced --compute auto
# 非标准配置，机器须有至少三个可用核心组
IMAGE_LAB_BACKEND=cpu python3 course/console_cluster.py --demo --cpu-cores 3 --workers 6 --grid 3x2 --pipeline fast
```

不指定 `--cpu-cores` 时保留现有亲和性。固定网格与自动路由分开选择。固定边长可用 `--tile-side N`，自动路由自行选块。旧式路由默认 legacy 流程，自动路由默认 fast。通过 `--pipeline legacy|shared|async|fast` 可分别比较独立暂存、共享输出、后台批量提交和完成事件唤醒。已有镜像保留原容量。新盘默认 1 GiB，可用 `--image-mib 2048` 显式创建 2 GiB 新盘，上限 4 GiB。自动模式下，宿主机可用空间达到 8、4、2 GiB 时分别选用 1 GiB、512 MiB、256 MiB，低于 2 GiB 时选用 64 MiB。

在「设置 → 服务器资源」查看运行内存软预算（默认 768 MiB）、单进程虚拟地址空间上限、共享原图池、每事务块缓存和持久化磁盘。已有磁盘可以在文件系统页接受扩容建议，也可以在设置中指定容量。迁移会先校验源盘，重建后逐文件核对，并在实例目录保留 `disk-before-*.img`。使用大于 1 GiB 的镜像前需同步更新 `af-image-fs` 和 `af-image-worker`。旧版程序不识别比例网格，使用新网格后不要混用旧程序读写。

## 在 Linux 重现

依赖 C++ 编译器、CMake 3.14+、Python 3.9+ 与开发头文件、libsqlite3-dev、libssl-dev、libzip-dev、libpng-dev、zlib1g-dev、python3-opencv、python3-pil、python3-requests。进程终止接口使用 Linux pidfd。以下命令从仓库根目录执行。

```bash
export AF_GUI=NO AF_POSTGRESQL=NO AF_OSTYPE=linux
build=$(mktemp -d)
cmake -S afanasy/src/project.cmake -B "$build/a/b/c" -DBUILD_TESTING=OFF
cmake --build "$build/a/b/c" --target afserver afrender af-image-worker af-image-fs -j4
export PATH="$(dirname "$(find "$build" -type f -name afserver -executable -print -quit)"):$PATH"
python3 -u course/integration.py
```

若生成器输出目录与构建树不同，请将三个可执行文件所在目录加入 PATH。构建和验收的自动化入口为 [.github/workflows/image-lab.yml](../.github/workflows/image-lab.yml)。脚本使用临时端口和独立的存储目录，结束时关闭本次启动的进程。日志、输入、正式像素和事件保存在 course-runtime 下。演示延时以毫秒为单位，默认 0；测试打开它以便稳定选中正在运行的 PID。

## 接口约定

- **提交与 C**：调用 submit(pixels, width, height, operation, priority, side)，返回原生作业 ID 和私有目录。pixels 为从左上逐行排列、无行填充的 RGB8，operation 可选 gray、invert、gaussian、sobel、median，priority 可选 normal、high。job key 为服务端提交适配器生成的 32 位十六进制串。块号从 0 按行优先递增，descriptor() 返回输出矩形。
- **派发与恢复**：同级按就绪序号调度，高优先级先领取，正在运行的块可以继续。重派使用原优先级和新的入队顺序。每次原生任务启动时，服务端把新的 starts_count 注入 IMAGE_ATTEMPT，并通过任务上报的辅助编号校验本次尝试；旧尝试的状态不能完成当前任务。Linux 执行端负责回收计算子进程。示例提交允许失败后三次重试。
- **B 的存储接口**：[tile_store.h](../afanasy/src/image_lab/tile_store.h) 的 stage 接收本次尝试的完整 RGB8 缓冲，commit 由 afserver 在收到对应成功上报后调用。成功返回包含首次确认及已提交重放；错误抛出异常并保留任务错误记录。过期上报在调用 commit 之前过滤。所有像素和作业数据通过自建 inode 镜像 disk.img 保存。afserver 先持久化每个正式图块。最后一个图块提交后生成无损 PNG，再发布作业完成状态。执行事件日志仍在宿主侧供管理台读取。
- **D 的进程与事件接口**：[control.py](control.py) 提供 read_events(job_key, cursor)，返回下一字节游标和完整事件列表。时间是 Unix 毫秒，块号和尝试号关联同一次执行，服务端的 dispatch_sequence 表示实际派发次序。started 记录真实 PID，exit-N 或 signal-N 表示退出原因，killed/failed、requeued、committed、commit_failed 表示后续状态。调度序号仅在同一次服务器运行期间有效。画布只读取已提交结果。
- **D 的终止接口**：已完成管理员身份和作业权限校验的后端调用 terminate_attempt(job_key, tile, attempt, pid)。该接口固定进程句柄并检查真实可执行文件、作业和尝试环境，防止 PID 复用或旧页面操作误杀。普通用户的事件与结果查询同样须由业务后端校验作业归属。服务端、执行端需在同机、同一可信系统账号下运行，共用私有 IMAGE_LAB_ROOT。公开用户登录及前端按钮由 D 对接。

## 通过条件

单块灰度像素与串行值一致。普通作业的四块同时占用四个不同 PID，随后提交的高优先级两块按入队顺序获得接下来的两个派发位置。终端终止某一次计算后，受影响的块使用新 PID 重派，其他块保留，最终结果逐字节正确。管理接口拒绝错误尝试号，终止正确尝试后同样可完成。存储测试覆盖边缘块、部分写入、确认丢失重放以及迟到重复结果。

## B 模块 · disk.img

所有进程共用 IMAGE_LAB_ROOT/disk.img。超级块记录版本和容量，两个交替的元数据区各含世代号、CRC、inode 表与空闲块位图。目录由父 inode 编号与子项名称解析。数据块 4096 字节，其中 4 字节指向下一块。写事务持独占文件锁，先分配空闲块，写入并刷盘，再发布新的元数据检查点。空间不足时读者仍看到先前完整的文件和位图。共享读锁允许多个 Worker 同时取数。事件日志及 Afanasy 自身的节点状态仍采用各自的存储。

首次提交会创建 64 MiB 镜像。也可以先运行以下命令，以 4096 字节为单位指定新镜像容量。已有镜像按原容量打开。服务端、执行端、提交端应共享同一私有目录及镜像。本版本使用 Linux 小端格式。新建 v2 镜像使用数据块 CRC32。旧 v1 继续读写，校验会报告缺少数据块校验值。请用同一版程序访问镜像。

```bash
export IMAGE_LAB_ROOT="$PWD/course-runtime"
mkdir -p "$IMAGE_LAB_ROOT"
af-image-fs init 16384
af-image-fs verify
af-image-fs list /
af-image-fs list "/$JOB_KEY"
af-image-fs read "/$JOB_KEY/result.png" > recovered.png
```

镜像内每个作业保存 manifest（尺寸、块边长、操作和优先级）、source.rgb、上传的 original.png 或 original.jpg、tile-N.rgb 及 result.png。stage 的尝试文件与正式块分名，commit 在同一事务中重命名并确认；最后的 PNG 若因空间不足而写入失败，最后一块回退到暂存状态。进程若在最后一块提交后、拼图前崩溃，重启后直接从正式块拼图。旧宿主目录中已完成的作业可用 `af-image-fs import-completed "$JOB_KEY"` 导入，工具校验所有块后一次提交，保留原目录。单独持有正常关闭后的镜像也可以列出和导出已完成作业。

## C 模块：真实图片往返

单机集群启动后，在已配置 Afanasy Python 客户端与 IMAGE_LAB_ROOT 的提交环境安装 python3-opencv，并运行：

```bash
/usr/bin/python3 course/image_job.py photo.jpg result.png --operation gray
/usr/bin/python3 course/image_job.py photo.png inverted.png --operation invert
```

输入按文件内容识别 PNG 或 JPEG，解码为原始存储方向的三通道 RGB8（舍弃透明度）。原文件和解码像素保存在镜像内的作业目录。afserver 提交最后一块后按坐标拼图，把完整 PNG 写入镜像再发布作业完成。下载命令直接导出该 PNG。集成测试使用 130×150 的非对称彩图、64×64 图块和独立的整图参考，重新打开实际导出的 PNG 逐像素比较。JPEG 的参考输入取自有损编码后的解码图。

## D 模块：管理台

Linux 构建需包含 afserver、afrender、af-image-fs 和 af-image-worker，并把它们放在 PATH 中。安装 python3-flask、python3-opencv；用于投影演示的 Linux 浏览器可安装 fonts-noto-cjk 显示中文。创建两个普通用户和一个管理员，密码通过终端交互输入。没有内置密码。

```bash
export IMAGE_LAB_ROOT="$PWD/course-runtime/demo"
mkdir -p -m 700 "$IMAGE_LAB_ROOT"
/usr/bin/python3 course/web.py account alice --role user
/usr/bin/python3 course/web.py account bob --role user
/usr/bin/python3 course/web.py account manager --role admin
IMAGE_LAB_DEMO_DELAY_MS=5000 /usr/bin/python3 course/console_cluster.py
```

浏览器打开 http://127.0.0.1:8080。在普通窗口上传 PNG/JPEG，选择操作与优先级。在独立浏览器会话登录管理员，查看全部图像作业和按优先级、真实入队序号排列的就绪队列。打开作业后，图块画布保留执行端编号和颜色标记。点击进程时间线中的计算条可定位图块。在资源监视器展开作业，可查看计算进程并终止单次计算。执行历史会显示退出、重新入队、新 PID 接手和正式提交。下载返回镜像中的最终 PNG。性能实验使用默认延时 0。

管理页使用 Afanasy Browser 的原生 TaskItem、状态渲染和样式，图片作业继续使用原有 afserver/afrender 协议。角色、密码哈希和会话保存在私有 web.sqlite 中。Flask 接收 HTTP 请求，原生 af-image-fs 校验登录、会话与权限，并在创建镜像作业时写入经验证的所有者。普通用户只能经服务端读取自己的作业、增量事件、图块和结果，管理员可查看全局并终止核验过的计算尝试。旧作业及 CLI 提交的无所有者作业仅对管理员可见。课程模式下原生控制端口仅绑定本机 IPv4 并拒绝浏览器 HTTP，浏览器统一使用认证入口；同机能运行原生客户端或读取运行目录的 OS 账号属于受信任运行环境。退出登录或重置密码会撤销对应会话。

CI 在真实四执行端集群中启用 IMAGE_LAB_BROWSER_TEST=1，使用两个隔离 Chromium context 检查两个普通账号的作业隔离，再在其中一个会话改用管理员登录。测试点击终止按钮，核对页面上的旧、新 PID 与尝试号，并检查下载的 PNG 和已验证的参考输出完全一致。截图随 image-lab-evidence 测试产物保存。

### 测试中心

管理员可在「预设测试 → 功能正确性 → 死锁处理」运行银行家算法、等待图检测和自动解除三项实验。Web 进程用同一个资源管理器协调 6 个上传通道与 1 个登记锁。上传最多同时占用各 1 个，单独修改元数据只声明登记锁。申请会先试分配，找不到安全序列就撤销试分配并等待。等待图检测先排除可完成的持有者，避免把多实例资源的普通排队误判为死锁。若仍有闭环，环内最后等待的线程退出临界区，逐层释放资源并唤醒其他线程。监控接口 `/api/memory` 的 `upload_resources` 提供当前空位、等待数和本次启动以来的干预次数。

实验使用独立的 1 个通道和 1 个登记锁，反向申请以复现竞争。仅解除实验关闭银行家检查，在写入前回退并按固定顺序重试。在线请求若触发回退会返回 HTTP 409 和 Retry-After，避免自动重放已有副作用的提交。此机制只跟踪同一 Web 进程内注册的资源，不跟踪 Linux 文件锁、SQLite 内部锁或其他进程。

管理员从「预设测试」选择 T01–T14，进入「自定义测试」核对配置、负载、故障、执行与目标。预览通过才可启动。网页只接受声明式 JSON。「测试记录」保存本机计划和报告。记录和案例均可在本地逐轮离线回放，或在新窗口同步回放作业和资源监视器。预设需至少三轮并通过对应校验，单项验证需单次通过并有实测证据，均可手动加入「历史回放」。预设与回放共用三个测试目的和十个功能类别，14 组模板与 40 项验证合并为 49 个条目。内置[18 个开发者案例](cases/README.md)，其余条目可从测试记录中收录本机精选。历史材料保存在项目外，不自动导入。功能验证结果随测试报告和回放展示。

| 模板 | 默认对照 | 解释范围 |
|---|---|---|
| T01 并行计算 | 执行端 1、2、4、8 | 默认每用户 3 张，按测试计划配置工作量 |
| T02 图块粒度 | 块边长 64–512 像素 | 固定分辨率和算子 |
| T03 负载与容量 | 到达率 2–16 张/秒 | 同时核对提交偏差、拒绝和实际完成率 |
| T04 调度与公平性 | 同级用户轮转、同级 FIFO、同级自适应 | 对照普通作业最长等待与急件等待中位数 |
| T05 内存与缓存 | 缓存块数 0–128 | 重复输入不能直接证明镜像块缓存命中 |
| T06 文件系统 | 四条提交流水线 | 测量整条作业路径，不能单独推断设备带宽 |
| T07 故障与恢复 | 中断 0、1、2 次 | 逐次核对重派与唯一提交，含延时 |
| T08 自适应配置 | 固定与自动分块 | 保持执行端和资源预算不变 |
| T09 综合稳定性 | 周期提交、混合优先级、计算进程退出 | 短场景不代表长测 |
| T10 用户态虚拟内存 | 3 个模拟页框、两种访问串、四种策略 | 页框可调 1–8，缺页数来自用户态页表 |
| T11 文件块缓存对照 | 两块缓存、三种策略 | 专项可调 1–4 块，数据读取调用数不等于物理读盘次数 |
| T12 在线备份与恢复 | 16、32、64 MiB | 也可固定为 16–128 MiB，核对快照进度和成品哈希 |
| T13 服务器崩溃续跑 | 三个中断点 | 可单选时点，检查缺块重算与像素一致性 |
| T14 死锁策略对照 | 三档竞争、两种策略 | 每档默认 24 对请求，核对提交和资源归还 |

T01–T09 是图像负载矩阵，T10–T14 直接运行核心实验。详见[实验与回放](STUDIO.md#t10t14-核心实验与回放)。

命令行与网页使用相同的计划校验器、执行器和统计逻辑。先按本页准备 Linux 原生程序、Python 依赖、可用的 systemd 用户服务和 cgroup v2 内存控制器。在仓库根目录运行以下命令。最后一步的编号取自运行命令首行。

```bash
python3 course/test_center.py template T01 > plan.json
python3 course/test_center.py validate plan.json
python3 course/test_center.py preview plan.json
python3 course/test_center.py run plan.json
python3 course/test_center.py report RUN_ID
```

版本 1 计划的 `base` 采用系统手动设置字段，未指定项交由同一启动器决定。选择继承时将当前可用值复制到计划。冻结当前配置保留可确定的实例参数，逐图动态决策仍按路由规则执行。每组展开后再次调用 `resource_settings.validate`。网页自存模板位于本浏览器，跨机器使用请导出 JSON。

- `design` 为 `single` 时允许一个变量。全组合使用 `full` 和 `sweep`，例如 `{"cpu":[1,2],"workers":[1,2,4]}`。指定对照使用 `scenarios`，将 `sweep` 置空，并在 `scenarios` 数组中给出各组覆盖参数。
- `workload` 支持 Natural120、Kodak24 或 SIPI70、固定尺寸、顺序或随机选图、重复首图、急件比例和固定种子。闭环按用户串行，突发、固定速率、周期和随机到达共用最多 32 个客户端线程。每轮从原始样本校验哈希并统一编码为 PNG。
- `fault` 仅允许指定测试实例内的忙碌计算进程退出。通过管理员接口校验作业、图块、尝试和 PID，原始事件保存在报告中。故障未发生、重派失败、提交缺失或像素错误均不能判为通过。
- `execution` 控制轮次、轮换或随机顺序、超时、内存采样间隔、像素校验与失败处理。最多 64 个配置、192 组次、6000 个作业。每组最多 240 个作业和 9600 万输入像素。每组使用独立服务、端口、账号、CPU 亲和性、内存硬上限与镜像。宿主机仍可能出现资源竞争。停止请求在下一检查点生效，保留已完成轮次。
- 吞吐从首次请求到最后一次下载结束计时，P95 取单作业上传至下载的第 95 百分位。峰值读自服务组 `memory.peak`。约束逐轮检查，性能按各组中位数比较。未校验像素、有观察延时或负载不同的对照不推荐正式设置。均衡默认保留最高吞吐 95% 以上的候选，先比较内存再比较 CPU 秒。采样不足三轮会提示复测。

记录位于 `$IMAGE_LAB_ROOT/preset-runs/matrix-*/`，CLI 未设置根目录时使用 `course-runtime/preset-runs/`，也可指定 `--archive`。每组结束后回收临时镜像。导出的报告包含执行环境、运行器和原生程序哈希、计划、实际配置、逐作业事件与内存采样。管理员确认应用前会在本轮目录保存 `before-*.json`，再走正式设置的校验和空闲切换流程。应用会替换手动配置，测试镜像大小、负载与故障参数均排除在外。

### 随计划执行的功能验证

管理员在「测试中心 → 预设测试」查看类别和验证条件，进入自定义测试后调整专项。启动后实时查看进度，在测试记录中复查结果和证据。详见[功能验证](STUDIO.md#功能验证)。

就绪队列可以查看全局作业或当前测试的实际派发顺序。队列按调度顺序分页，每页最多 16 块，可按作业筛选。新上传使用自适应分块，默认的 64 像素切块若会产生超过 128 块，则逐级加大块边长。原始分块超过 64 块的新上传关闭人为演示延时。已有作业继续按原配置执行，固定分块的验收脚本沿用自己的测试参数。

在「设置 → 个人账号 → 系统设置」可切换配色方案、界面语言和字体。偏好按登录账号保存在当前浏览器中。管理员可在「测试中心 → 预设测试 → T07 故障与恢复 → 手动演示」点击「启动样图演示」。它提交一个带观察延时的 3×3 鹦鹉作业，何时终止由操作者决定。普通上传的作业也可用同一个面板手动终止。终止信号只发给卡片上的当前计算 PID，受影响图块重新入队，其他图块继续处理。一键测试在独立集群按预设步骤运行，面板提供观察。普通用户可以查看自己作业的执行情况。

## LRU 块缓存实验

IMAGE_LAB_CACHE_BLOCKS 指定每个打开的 Disk 句柄可缓存多少个 4096 字节的数据块，默认 64，设为 0 即关闭。启动整个集群之前设置，提交端及其子进程应使用相同设置。容量按需分配；可设范围为 0–262144。链指针、完整文件与矩形行读取共用缓存。命中把块移到最近使用位置，满时淘汰最久未使用的块。写入直接更新镜像，在写入前作废对应缓存项。缓存寿命与持有文件锁的事务一致，其他进程写入后重新打开镜像会冷启动；每次独立打开的元数据读取单独计数。

固定序列为 AABACABACABDDDCA。四个一块长的小文件分别对应四个不同的镜像数据块。每种容量在同一镜像上新开一个句柄，从空缓存按同一顺序读取 16 次。命中率为命中次数除以数据块访问次数。data_preads 在 pread 调用处计数，metadata_preads 另记挂载检查点等元数据读取。实验用 strace 按 disk.img 路径核对系统调用总数；操作系统页缓存也可能满足这些调用，计数反映应用到内核的镜像读取。

在构建好的 Linux 环境运行以下命令。脚本创建独立的临时镜像，检查返回数据的 CRC，并输出可保存的 JSON。完整 CI 还会依次以 0、1、2、4 块容量重启服务与执行端，在每种配置下重新处理 130×150 的 PNG/JPEG 并逐像素核验灰度和反色，同时核对最终 PNG 的 SHA-256。

```bash
python3 course/cache_benchmark.py --output course-runtime/lru-results.json
IMAGE_LAB_CACHE_BLOCKS=64 IMAGE_LAB_CACHE_TEST=1 /usr/bin/python3 course/integration.py
```

## 管理员备份区和只读挂载

在文件系统的独立备份区可以手动备份、检查 SHA-256 和原生镜像结构、查看历史目录、回滚或删除版本。备份保存在实例下的 `backup-area/<版本号>/disk.img`。默认与主盘共用宿主卷，能防止主镜像内的误删，不能防止整块宿主磁盘丢失。可在启动前为该目录挂载独立存储。备份含所有账户的镜像内容，仅应授权可信管理员访问。

托管服务启动 30 秒后首次检查，之后每 5 分钟检查一次。没有可用版本时创建初始版本。距离最新版本至少 24 小时且镜像发生变化时进行下一次自动备份。运行、待处理、暂停作业或维护时推迟。自动备份和回滚保护版本各保留最近 3 份，手动版本需自行删除。空间检查保留至少一份主镜像大小且不低于 256 MiB 的宿主空间。

回滚时阻止并发写请求，要求主盘容量、作业目录和作业文件清单兼容。先校验和暂存目标，再保存当前盘，最后原子替换主镜像。账户、调度器和配置不会随主盘回滚。跨作业状态恢复请使用 `course/instance_snapshot.py` 的离线整实例快照。备份区与附加镜像不递归纳入整实例快照。

将可信的 ImageNexus 镜像放在实例的 `volumes/<磁盘名>/disk.img`，磁盘名由 1 到 48 个英文字母、数字、下划线或连字符组成。管理员刷新后可校验并只读浏览目录。挂载为本次 Web 服务中的目录快照，重新挂载可刷新。卸载保留原文件。它不会改变主盘容量和作业写入目标。

内存软预算按服务组实际 PSS 与 SwapPss 之和核算。上传准入、缓存、路由、队列和自动并发还受物理可用内存约束。

## 整盘备份与恢复

在已构建的 Linux 环境设置 IMAGE_LAB_ROOT 指向运行目录，再执行：

```bash
af-image-fs backup ./online-backup.img
mkdir ./restored
af-image-fs restore ./online-backup.img ./restored
IMAGE_LAB_ROOT="$PWD/restored" af-image-fs list /
IMAGE_LAB_ROOT="$PWD/restored" af-image-fs list "/$JOB_KEY"
IMAGE_LAB_ROOT="$PWD/restored" af-image-fs read "/$JOB_KEY/result.png" > restored.png
sha256sum restored.png
```

备份持有镜像共享锁直到复制发布。已开始的写事务先结束，计算进程和读事务可继续，新的镜像写入等待备份结束。备份和恢复都检查超级块与元数据检查点，将完整副本刷盘后发布到目标路径。目标已存在时操作失败，恢复默认写入调用者指定目录的 disk.img。镜像包含备份时点的作业目录、图块和已提交的最终 PNG。运行中的作业保留当时已提交的图块，调度状态、宿主侧事件日志和 Web 账号由各自的存储管理。

集成测试在一个六块作业的最后两块开始计算时备份。恢复副本应包含该作业的前四块及其描述，活跃镜像随后完成全部六块。四个先前完成的作业逐文件比对恢复副本，并校验最终 PNG 的 SHA-256。

## 服务器崩溃续跑

重启 afserver 时沿用同一运行目录和磁盘镜像。服务端读取已有 Afanasy 作业和镜像中的正式图块，将正式块恢复为已完成，将缺块重新入队。尝试编号在派发前先写入镜像，旧 Worker 的回报不能代替重启后的尝试。新尝试开始时回收同块的旧暂存文件。

图块发布与最终 PNG 发布分别使用镜像检查点。重启若发现图块已经齐全而 PNG 缺失，会直接拼接，不再派发任何图块。最终 PNG 可读后才发布作业完成。正常运行时若拼图因镜像满而失败，最后一块回退至暂存状态。续跑依赖已有 Afanasy 作业记录及其磁盘镜像。

运行 Linux 集成测试并加上 IMAGE_LAB_CRASH_TEST=1，可在计算中、完整数据暂存后且确认前、最后一块提交后且拼图前对 afserver 发送 SIGKILL。验收记录三次恢复的实际重算块、Afanasy 的完成计数和整图逐像素比较。测试保留原执行端，让重连和迟到回报经过真实任务通道。

## 调度策略对比

启动时用 `python3 course/console_cluster.py --workers 4 --scheduler weighted` 选择策略。省略参数时读取 `IMAGE_LAB_SCHEDULER`，默认 `priority`。所有模式都按块派发，已运行的图块继续计算。重派保留作业优先级并取得新的就绪序号。

先按当前在线、允许接单的执行端数 N 计算额度。两类均有可派发块且 N 大于 1 时，急件并行上限为 N − ⌈N/4⌉。只有急件就绪时可以借用全部位置。普通件到达后不打断任何计算，后续空位按新额度分配。单端持续竞争时最多连续派发 3 个急件块，下一次派发普通块。实际派发事件记录可用端数、派发前在跑急件数、额度和是否触发保留位。只有成功派发才消耗机会。

先确定可派发的优先级，再在同级内应用策略。课堂验收选 `priority`，同级按就绪序号。普通类别有进展并不保证每个作业有固定等待上限。测试中心的「急件额度与普通件保留位」使用四端与两份多块作业复核这一点。旧实验中的跨级轮转结果仅供历史回放。

以 IMAGE_LAB_SCHEDULER_TEST=1 /usr/bin/python3 -u course/integration.py 启动独立实验，使用新建的测试镜像。实验使用同样两张确定性 PNG，普通作业 194×194、高优先级作业 190×190，块尺寸 64×64，4 个执行端，均执行反色，演示延时设为 0。先提交普通作业，观察其前四块派发后再提交高优先级作业。每策略三轮，并交替先后次序。验收检查实际到达和派发顺序。

时间由服务端事件计算，以首块入队为到达，分别测至高优先级首块派发和普通作业最后一块提交完成。JSON 记录每轮的实际到达间隔、两项时间、派发次序、均值和中位数，同时保留输出 PNG 与哈希。每份输出解码后与对应串行结果和其他轮输出逐像素比较。实验报告保存在本轮 course-runtime 集成测试目录中的 scheduler-results.json。

## 负载评估

原来的双作业实验用于验证派发规则，下面的独立入口用于比较规模和负载。先完成 Linux 构建，并将四个原生二进制所在目录加入 PATH。每一轮、每一种策略都启动隔离的原生服务和执行端、使用独立端口及全新镜像，不接触演示作业。常用示例：

```bash
# 先检查一组端到端样例
/usr/bin/python3 -u course/workload_benchmark.py --case size-small

# 四执行端压力实验，用配对次序交替减少先后效应
/usr/bin/python3 -u course/workload_benchmark.py --profile full --case burst-medium --case mixed --case sustained --rounds 3

# 单独改变执行端数量，比较同一策略同一用例的输出
/usr/bin/python3 -u course/workload_benchmark.py --case size-large --workers 1
/usr/bin/python3 -u course/workload_benchmark.py --case size-large --workers 4
```

| 场景 | 变量与用途 |
|---|---|
| `size-small/medium/large` | 默认块边长 64，单图尺寸分别为 130×150、257×193、513×385。先测大小和边缘块，再单独改变执行端数。 |
| `burst-medium/high` | 同尺寸、全普通级，quick 用 3/6 张，full 用 8/32 张，单图场景作为 1 张基线。全同级用于对比 FIFO 与短作业优先。 |
| `granularity-one/four/sixteen` | 默认 64 边长下，1×512²、4×256²、16×128² 的总像素和总图块数一致，改变作业粒度。 |
| `mixed` | 大普通作业及普通小图先提交，随后突发提交高优先级小图。 |
| `sustained` | 普通作业先提交，后续高优先级小图计划每秒到达一张。记录实际入队，不将计划速率当作达成速率。有限观测不能证明永久饥饿。 |

固定使用 CPU 反色和零演示延时。默认四执行端、64 边长、16,384 块镜像。容量预检同时估算数据块与 inode，不足时调整 `--image-blocks` 或负载。预检是规划估算，实际存储报错仍必须记录。输入由脚本确定性生成，但上传适配器串行提交，本实验不衡量并发 HTTP 上传吞吐。对照时查看每组的实际入队时间和有无预期的积压，不可只比较计划时间。

每个作业记录首块入队到首派的等待、同一次尝试从派发到启动的间隔，以及到末块正式提交后的成品就绪时间。对性能试验的正常路径，末块 `committed` 发生在最终 PNG 写入之后，脚本还检查原生完成状态并逐像素验证镜像中的 PNG，不把轮询间隔或下载传输时间算入就绪时间。指标按优先级拆分，输出样本量、中位数、最大值，至少 20 个样本才报告 P95。吞吐在整批完成后以首块入队到最后成品就绪作为分母，输出作业/秒和百万像素/秒。

新增的 `tile_first_dispatch_wait_ms` 按优先级统计每块首次入队到首次派发的等待。截点的 `tiles_still_waiting_at_cutoff` 和 `oldest_waiting_tile_ms_at_cutoff` 分别给出已入队仍未首派的块数和其中最老块的等待时间，即使所属作业已有其他块在运行也会计入。

用排队和派发事件构建就绪块队列曲线。同毫秒事件的先后无法由时间戳确定，峰值按先全部入队再派发记录为上界。观察截点默认为最后**计划**到达后 5 秒（`--window-ms` 可改），在截点另外报告未完成数、已入队但尚未首派的作业数、这些作业的最长已等待时间和就绪队列积压。计划已到但尚未实际入队的作业也可能被计作未完成，需用每作业时间记录区分提交和排队。超时、错误和校验失败不混入成功完成耗时，已发生的首派等待仍可报告。

结果在 `course-runtime/workload-*/` 的 `workload-results.json` 和 `workload-jobs.csv`，包含逐作业状态、派发次序、队列曲线、SHA-256 与运行配置，目录下另有各轮的原生日志。该脚本只跑无故障性能场景。杀计算进程、崩溃和磁盘满仍走既有验收；故障开销对照是下一步。当前文档不预填任何负载性能结论。

## 连续故障与长时间混合负载

在 Linux 源码根目录运行以下命令，原生服务、执行端、计算进程和镜像工具须在 PATH 中。测试在 `course-runtime/fault-soak-*/` 创建专用集群、镜像和账号，结束时停止该集群。

```bash
/usr/bin/python3 -u course/fault_soak.py --jobs 200 --minutes 30
```

默认四个执行端，两个普通用户使用独立 Flask 测试会话提交 PNG/JPEG、普通/高优先级、灰度/反色作业。先给目标作业留 6 秒观察延时，通过 pidfd 核对身份并终止同一块的第一、第二次计算。另一用户在每次故障后立即提交一张高优小图。随后在指定时间窗内分批并发提交其余作业，最多 12 个在途，常规作业的演示延时为零。`--minutes` 控制后续提交窗口，整轮还包含故障注入、排空和校验时间。

每项下载都与独立的整图串行计算逐像素核对。验收还检查每个图块的正式提交次数、事件尝试号与镜像中持久化的 `attempts.bin` 表逐项相符、暂存文件残留、两次真实退出、重排、新 PID，并要求在两个窗口各有其他作业完成：第一次退出到第二次退出之间，以及第二次退出到目标图块正式提交之间。结束时检查原生完成状态、就绪队列和四个执行端的空闲状态。

资源采样覆盖测试用 `afserver`、四个 `afrender` 和可观测到的子进程。运行中约每 5 秒采样，排空后再静置 15 秒采三次，记录进程、僵尸、打开的文件描述符和 RSS。RSS 是逐进程驻留内存之和。峰值为实际采样所见，FD 和 RSS 与启动空闲区间对照。正常保留的作业和成品会占用资源，硬性验收与这两项观测值分别报告。另在恢复出的临时镜像副本上逐项移除本轮数据，核对根目录为空且空闲块数回到初始值；原始镜像保留复查。

运行目录中的 `summary.json` 给出汇总，`report.json` 含逐作业校验与采样。运行中可读 `admissions.jsonl`、`outcomes.jsonl` 及 `resources.jsonl`；目标作业目录的 `events.tsv` 可重放两次故障。快速检查入口为 `--jobs 6 --minutes 0`。

若需从同一次运行独立复查，可运行 `/usr/bin/python3 course/fault_soak.py --recheck course-runtime/fault-soak-实际目录名`。命令读取已保留的镜像与原生事件，将重读 PNG 与串行结果及原用户下载的 SHA-256 比较，输出 `audit.json` 和更新的 `summary.json`。运行时资源与下载行为仍引用原 `report.json` 的观测。

### 用户终端

在仓库根目录用 Python 3.9+ 运行 `course/image_cli.py`（依赖 `requests`，可用 `python -m pip install requests` 安装）。服务默认地址为本机 8080。普通实例可用网页首次设密，或用 `setup-status` 查询后执行 `setup`，依次输入设置码、管理员密码、用户密码。演示实例直接登录。会话保存在当前系统用户的 `~/.image-lab/` 下，按端口与 profile 分开。浏览器与终端各自登录。

#### 权限与 Agent 调用

网页、终端和 Agent 共用本机 HTTP API。教学系统的权限入口位于 [web.py](web.py)，按 HTTP 方法与 Flask 匹配的路由模板查[命令表](command_access.py)。未登记的 API 默认拒绝。原生会话层校验身份和角色，具体操作继续校验作业归属、文件所有权、配额和计算尝试。管理员可暂停或恢复他人作业，取消与删除仍限所有者。管理员也不能读取其他账号的个人文件。启动服务、直接操作磁盘镜像和宿主机命令留在服务运维层。

运行 `python3 course/image_cli.py --profile alice capabilities` 获取当前身份的操作清单。清单包含公共入口，具体资源能否操作取决于所有权和当前状态。用 `命令 --help` 查参数。

| 用途 | 常用子命令 |
|---|---|
| 身份与设置 | `me`、`register NAME`、`settings`、`password`、`recovery-code`、`reset-password NAME`、`close-account`、`logout` |
| 图片库 | `gallery`、`gallery-put PATH`、`gallery-get ID PATH`、`gallery-remove ID`、`submit --library-id ID` |
| 私人文件 | `storage` 的 personal 列表、`file-put PATH`、`file-verify ID`、`file-get ID PATH`、`file-remove ID` |
| 作业与进度 | `detail KEY`、`events KEY --cursor 0`、`tile KEY 0 PATH`、`wait KEY --timeout 120`、`verify KEY`、`download KEY PATH` |
| 管理员资源操作 | `workers`、`hold 0 on` 暂停接单、`hold 0 off` 恢复、`goal balanced`、`health`、`usage KEY`、`capacity`、`allocation KEY result.png`、`settings --system` |
| 管理员实验 | `demo`、`photos`、`photo 1 PATH`、`performance`、`replays`、`replay MATRIX_ID`、`test-preview PLAN`、`test-run PLAN` |

Agent 优先复用用户已登录的 profile。自动登录可用 `login NAME --password-stdin` 从标准输入读取一行密码。其他凭据命令将 `--password-stdin` 写在子命令前，每行一个值，顺序与交互提示相同。不要记录会话文件、密码、邀请码或恢复码。普通命令成功时标准输出为 JSON，`watch` 逐行输出，`--preview` 另含终端图形。运行失败返回非零退出码，标准错误中的 HTTP 错误 JSON 包含 status 和 details。命令行语法错误由 argparse 输出用法并返回 2。用 `wait` 等待成品，暂停、失败或超时会非零退出。用 `verify` 时还须检查返回的 verified 字段。

```sh
python course/image_cli.py login user
python course/image_cli.py me
python course/image_cli.py submit dataset/kodim05.png --operation gray --priority high
python course/image_cli.py history
python course/image_cli.py watch JOB_KEY
python course/image_cli.py download JOB_KEY result.png
python course/image_cli.py logout
```

用提交返回的 32 位 `key` 替换 `JOB_KEY`。watch 输出逐块事件、尝试号、PID 和已提交块数；`--once` 只取一次，Ctrl+C 结束观察。下载成功会替换指定的目标文件。HTTP 429 表示服务端的急件额度已满。

```sh
python course/image_cli.py --profile admin login manager
python course/image_cli.py --profile admin queue
python course/image_cli.py --profile admin workers
python course/image_cli.py --profile admin terminate JOB_KEY TILE ATTEMPT PID
python course/image_cli.py --profile admin logout
```

终止参数取自 workers 当前运行行；后端验证管理员权限与计算尝试，旧 PID 或尝试返回 409。需要不同服务端口时，将 `--port PORT` 写在子命令前。终端通过网页的 HTTP 接口查询与提交，无需访问运行目录或安装原生二进制。

### 图像算子和计算后端

网页上传表单和用户终端均支持灰度化、反色及以下三种邻域算子。

```sh
python course/image_cli.py submit dataset/kodim05.png --operation gaussian
python course/image_cli.py submit dataset/kodim05.png --operation sobel
python course/image_cli.py submit dataset/kodim05.png --operation median
```

高斯模糊逐通道使用 5×5 整数核（两个方向权重均为 1、4、6、4、1），除以 256 后四舍五入。Sobel 先按 RGB 权重 77、150、29 转灰度，再计算 3×3 水平和垂直梯度，将两者绝对值之和截到 255。输入矩形分别多读两圈和一圈相邻像素，只在整张图的外边缘复制边界。提交和重派的单位仍是原图块。

中值去噪适合处理孤立的亮点和暗点。CPU Worker 多读一圈相邻像素，对 RGB 三个通道分别取 3×3 窗口内的中位数。整图外沿复制边界，块间从原图读取。串行校验使用 OpenCV 的 `medianBlur(decoded, 3)`。

常规 CMake 构建默认只生成 CPU 实现。在装有 NVIDIA 驱动、CUDA 头文件和 nvcc 的 Linux 机器上，可在原构建命令中添加 `-DIMAGE_LAB_CUDA=ON`，然后重新构建 afserver、afrender、af-image-worker 和 af-image-fs。CUDA 构建将 `image-filter.ptx` 放在 Worker 同一目录，部署时要一起复制。WSL 可指定 `CUDA_DRIVER_INCLUDE` 和 `CUDA_DRIVER_LIB`，也可用 `-DIMAGE_LAB_FILTER_PTX=/absolute/path/image-filter.ptx` 使用提前编译的内核。本次使用 CUDA 12.8 的 `nvcc --ptx -arch=compute_89 neighborhood.cu -o image-filter.ptx` 为 RTX 4060 生成 PTX。

默认路由下管理员可以设置 `IMAGE_LAB_BACKEND=cpu`（默认）、`cuda` 或 `auto`。强制 CUDA 只对高斯和 Sobel 生效，失败计入执行尝试。原始分块从 `IMAGE_LAB_TILE_SIDE`（1–4096，默认 64）起步。启用 `--route auto` 后改由资源路由选择候选块长，后端缺省为 auto。显式 cpu 始终使用 CPU。自动路径只尝试符合资源和尺寸条件的高斯，CUDA 初始化或执行失败后回退 CPU。执行事件 `cuda-computed` 表示成功使用 GPU，`cuda-fallback` 表示尝试后回退。

资源对照脚本需要 Linux cgroup v2、用户 systemd、NVIDIA SMI、Python requests 和可从 PATH 找到的四个原生程序。它启动独立端口上的临时集群，并为每组新建磁盘镜像。默认各做两轮，第二轮交换 CPU/CUDA 顺序：

```sh
python3 course/filter_benchmark.py --output course-runtime/filter-study-4060.json
python3 course/filter_benchmark.py --large-single --side 1024 --output course-runtime/filter-study-large-4060.json
```

同一 2048² 输入的块长对照、候选收益点复测以及 384 MiB 下的单执行端 CUDA 补测使用以下命令。表格与逐轮数据见实测报告（已离线归档）。

```sh
python3 course/filter_benchmark.py --large-single --side 512 --output course-runtime/filter-study-large-side512.json
python3 course/filter_benchmark.py --large-single --side 1024 --operation gaussian --rounds 5 --resume --output course-runtime/filter-study-large-4060.json
python3 course/filter_benchmark.py --low-only --workers 1 --backend cuda --rounds 1 --output course-runtime/filter-study-low-1worker.json
```

### 执行端数量验收

`console_cluster.py --workers N` 控制实际启动的执行端数量。一个执行端一次接一块，Linux 分配给服务的逻辑 CPU 数可独立限制。管理员面板显示已注册执行端；普通账号的作业面板按该作业的真实执行记录显示参与者。加权策略验收使用全新的集群，对 16 个普通块和 9 个高优块核对连续派发次序。

以下命令在仓库根目录的 Linux 环境运行，当前工作区构建的四个原生程序需在 PATH 中。执行端扫描需要用户 systemd、cgroup v2、iproute2、requests 和 OpenCV。默认使用临时端口、独立账号和新镜像。每个配置限定两个逻辑 CPU（主机须提供至少两个以复现实测）、768 MiB 服务内存、禁用交换，四档按轮次轮换顺序。实验在运行目录保留逐作业结果和失败记录。

```sh
mkdir -p course-runtime
python3 course/worker_scaling.py --worker-counts 1 2 4 8 --rounds 3 --output course-runtime/worker-scan.json
IMAGE_LAB_IMAGE_TEST=1 python3 course/integration.py
IMAGE_LAB_SCHEDULER_TEST=1 python3 course/integration.py
python3 course/mixed_fault_check.py --workers 4 --background-jobs 16 --no-fault --output course-runtime/joint-control.json
python3 course/mixed_fault_check.py --workers 4 --background-jobs 16 --output course-runtime/joint-fault.json
python3 course/submission_boundary_probe.py --output course-runtime/admission-boundaries.json
```

中断后加 `--resume` 可跳过同一实验设置已通过的组合。提交边界探针在隔离实例中分别模拟原生登记前中断和登记后确认丢失，核对重试后的镜像、宿主目录、原生作业、用户列表与下载像素。逐档结果和验收记录（已离线归档）


### 上传确认丢失后的重试

网页按账号、文件内容、文件名、算子与优先级在当前标签页保留待确认请求号。上传中断后，用相同设置重新提交；收到成功响应后，再次提交同一图片会创建新作业。终端提交成功时在结果 JSON 中返回 `request_id`，请求失败时在错误 JSON 中返回。为防止进程中断丢失请求号，Agent 可在首次提交前生成并保存请求号，重试时用相同参数和相同的 `--request-id 原请求号`。HTTP 客户端可在 `POST /api/jobs` 发送 `Idempotency-Key` 或表单字段 `request_id`，使用 1–128 个字母、数字、连字符或下划线。

Web 数据库以账号和请求号绑定作业键及上传指纹。重复确认返回同一份 201 回执，参数冲突返回 409，原生登记未获确认时返回 503。镜像重试校验原始文件和元数据，调度器按相同作业键复用已有登记。旧客户端在服务端仍待确认期间可按相同输入重试。若成功回执只在 HTTP 传输途中丢失，客户端必须重用显式请求号。恢复需要沿用原 Web 数据库、镜像及调度目录。重试会接续原目录；尚未重试的挂起请求保留输入。

## 答辩复演与实验模式

按本页开头构建 Linux 二进制，确保 PATH 同时包含 afserver、afrender、af-image-fs 和 af-image-worker。另装 python3-requests、python3-pil、libvips-tools 与 time。用新的私有运行目录演示，首次打开网页时从该目录的 setup-code 读取一次性设置码，给 manager 和 user 设密，再注册第二名普通用户。建议先演示四端严格优先。在同一终端执行下列命令，另开终端读取设置码时，使用打印出的完整路径。

```bash
export IMAGE_LAB_ROOT="$(mktemp -d)"
echo "$IMAGE_LAB_ROOT/setup-code"
python3 -u course/console_cluster.py --workers 4 --scheduler priority
```

用户可批量选图。前面几份已受理时，如中途出现限额，表单只保留未完成的部分。暂停会停止新派发并保留已提交块，继续时接着处理剩余图块。取消使作业停止处理，已完成、已取消或失败作业才开放删除。删除会回收镜像内的原图、图块与成品。管理员终止 PID 属于单次尝试的故障注入，未提交块仍可重派。

```bash
python3 course/image_cli.py login user
python3 course/image_cli.py submit dataset/kodim05.png --operation median
python3 course/image_cli.py watch JOB_KEY --preview
python3 course/image_cli.py --profile admin login manager
python3 course/image_cli.py --profile admin slots 2
python3 course/image_cli.py --profile admin slots 4
```

终端取消、删除分别为 `cancel JOB_KEY` 和 `delete JOB_KEY`。删除会永久清除该作业数据。slots 在 1 至已启动的执行端数之间调节允许领取新任务的槽位，当前计算正常结束。它不会销毁或新建进程，重启按 --workers 初始化。sjf 按同级总块数选作业，fair 在同级按所有者轮转。详见下方派发规则。

普通 Web 上传默认限制全局 32 份活动或待确认作业，可在启动前用 IMAGE_LAB_MAX_ACTIVE 调整，0 关闭。IMAGE_LAB_USER_UPLOAD_BYTES 限制每名用户通过常规入口累计保留的原始文件字节，默认 0 关闭；不计存量、图块、解码副本与结果。达到上限分别返回 429 和 413。CLI 通过同一 API。IMAGE_LAB_BACKEND=auto 是实验选项，CUDA 构建仅为至少 2048×2048 的高斯任务尝试加速完整 1024×1024 块，手动对照使用 IMAGE_LAB_TILE_SIDE=1024，启用 --route auto 时由路由选块。显式 cpu 仍是默认选项。auto 在驱动调用抛出异常时回退 CPU，操作系统强制结束进程仍依赖调度重派。

### 重做对照

下方旧版实测表保留原始口径。当前联合实验对比同级 FIFO 和同级短作业优先，不能直接复用旧数据。

```bash
python3 course/policy_acceptance.py
python3 course/joint_matrix.py --rounds 5 --output course-runtime/joint-repeat.json
python3 course/whole_image_baseline.py --output course-runtime/whole-repeat.json
```

联合实验用相同输入和第 4 号图块暂存前的同步点。归档运行把四组分在不同 CPU 对上并轮换，复演脚本默认依次运行，减少同时执行的干扰。各条件五轮中位数如下。时间按服务事件计算。

| 模式 | 急件首派等待（秒） | 急件就绪（秒） | 普通批次完成（秒） |
|---|---:|---:|---:|
| FIFO，无故障 | 29.420 | 31.432 | 34.718 |
| FIFO，单次故障 | 29.342 | 31.362 | 35.404 |
| 严格优先，无故障 | 1.012 | 3.031 | 34.408 |
| 严格优先，单次故障 | 1.009 | 3.041 | 34.566 |

外部对照为单张反色，编码输入相同，每组 3 轮且逐像素检查。libvips 和 OpenCV 计本地新进程启动、读取、运算与 PNG 写出，Image Lab 计常驻服务从上传到下载。两类峰值分别采用进程最大 RSS 和服务组 memory.peak，不能直接等同。2048² 中位时间分别为 0.364、0.817 和 4.555 秒。实验期间同机还有不同核上的独立任务。

20 轮联合记录（已离线归档） · 27 轮整图对照（已离线归档） · [英文报告](Image-Lab-Report.docx)


## 优先级与运行时策略

管理员在「就绪队列 → 主集群调度策略」切换，也可用终端查询或修改。切换影响后续派发，已经启动的图块继续执行。常规启动按 --scheduler 初始化，默认 priority。隔离验收集群的策略独立。

```bash
python3 course/image_cli.py --profile admin scheduler
python3 course/image_cli.py --profile admin scheduler adaptive
python3 course/image_cli.py --profile admin scheduler priority
```

| 模式 | 有资格领取当前执行端时如何选块 |
|---|---|
| priority | 额度内先派急件，同级取最早就绪的块。 |
| fifo | 兼容旧配置，现与 priority 一致。 |
| weighted | 同级按用户轮转，一个用户每轮连续取至多两块。 |
| sjf | 同级总块数较小的作业先派，相同则按就绪序号。 |
| fair | 同级按用户轮转，每次一块。 |
| aging | 同级等待达到阈值的块按就绪顺序先派，其余按短作业优先。 |
| adaptive | 同级出现超时块时选 aging，否则多用户时选 fair，单用户时选 sjf。 |

启动参数 --aging-ms 默认 30000。轮转按图块次数计；不同图块的 CPU 成本可能不同。自适应依据当前可派发集合逐次决策。管理台的「执行历史」和终端 watch 保留原生派发时的模式、实际规则、优先级、等待时长和就绪序号。旧记录只显示原有信息。队列快照无法预知执行端约束和后续到达，复盘以派发记录为准。

### 验收用例

单端先执行一个受控作业，依次确认甲的 3 块普通作业 A、乙的 2 块普通作业 B、甲的 4 块急件 C 均已入队，再由管理员切换策略并放行。每种策略独立复验，核对实际派发序列、三个输出的像素、管理员权限和旧事件的策略。老化例将阈值缩短到 200 ms，其余测试用 120000 ms 避免意外触发。

```bash
for mode in priority weighted sjf fair aging adaptive fifo; do
    python3 course/priority_acceptance.py --policy "$mode" --output "course-runtime/priority-$mode.json"
done
```

七种模式实测记录（已离线归档）


## ImageNexus 演示账号与回放

在配置好四个原生程序的 Linux 环境中运行 `python3 course/console_cluster.py --demo --workers 4`，打开 http://127.0.0.1:8080 。演示运行目录固定为 `~/.local/share/tileflow-demo`。默认创建一个管理员和四个普通用户。新增管理员可使用邀请码注册。首次建立时可指定 `--managers N --users M`，两项均支持 1 到 100。重启沿用已有账号，不重写密码或覆盖常规实例的数据库。常规运行仍按 IMAGE_LAB_ROOT 使用独立的首次设密流程。原生进程名和源码目录保留上游 CGRU/Afanasy 标识。

| 演示角色 | 默认账号 | 初始密码 | 工作范围 |
|---|---|---|---|
| 管理员 | manager1 | 123456 | 查看全局队列、工作进程、作业与测试记录，切换策略、调整槽位、终止计算尝试、生成管理员邀请码。删除和取消限本人作业。 |
| 普通用户 | user1 至 user4 | 123456 | 上传、选算子和优先级、查看本人事件和成品、取消本人作业、删除已结束的本人作业。 |

管理员从测试记录选择一轮查看验证结果。固定专项在独立环境执行，证据保存在该计划的报告中。


## 内存与资源

使用最新 Linux 二进制，启动前需安装 python3-pil、python3-requests、python3-flask 和 python3-opencv。管理员在「图像处理」查看实时资源，在「测试中心 → 历史回放」展开「内存与缓存」回看已完成的 T05 测试。普通用户只能查看自己的执行历史。

```bash
python3 course/console_cluster.py --demo --workers 4 --auto-slots --memory-mib 768 --user-memory-mib 384 --pool-mib 32 --pool-user-mib 16 --cache-policy lru
python3 course/image_cli.py --profile admin memory
python3 course/image_cli.py --profile admin slots auto
python3 course/image_cli.py pause JOB_KEY
python3 course/image_cli.py resume JOB_KEY
```

- `--workers` 启动固定数量的常驻执行端，每个端每次只接一个图块并派生计算子进程。自动槽位默认关闭。启用后以约 1 秒为周期，用「就绪块数＋忙碌端数」、启动上限和内存估算上限三者的最小值决定可领任务的前 N 个执行端，至少保留一个。内存估算上限为忙碌数加上剩余预算可放进的槽数，先扣除采样 PSS 和 32 MiB 余量。每槽按 CPU 16 MiB、CUDA 或 auto 128 MiB 估算。这些经验值允许实验校准。扩容在下一次采样生效，收缩须连续 3 次需求偏低，预算紧张时可直接收缩；已运行图块继续执行。管理员手动设置数字后切回固定上限。
- 上传在解码前检查图片头，临时预算按 6 份 RGB、3 份压缩输入和 1 MiB 固定余量估计，保留到提交适配器返回或失败。服务预算会考虑上一轮 PSS、并发上传预留和原图池，必要时先淘汰池内引用。单用户预算仅覆盖并发上传临时空间。预算设为 0 可关闭对应检查。超额为 HTTP 429；底层 Linux cgroup 可另行设置硬限制。当前机制不保证峰值小于软预算。
- `--pool-mib 0` 关闭共享池。原图的正式来源仍为镜像，超额输入会绕过缓存，池被清空或进程重启时也可读取原始数据。每个执行尝试保留独立的输出和提交校验。手动测试、历史作业与单独命令行原生提交可能直接走镜像。当前池复用输入，并未实现全局可写结果池或常驻 CUDA 上下文。
- `--cache-policy lru|fifo|clock` 调整每个镜像句柄的数据块淘汰策略，`IMAGE_LAB_CACHE_BLOCKS` 指定块数。块缓存生命周期是单次加锁事务。管理台的 pread 计数仅指数据块，按启动后累计；采样日志超过 16 MiB 时，启动器在读取完全部记录后清理已汇总的部分。需要完整逐事务日志的性能试验请使用独立测试脚本。
- 普通用户和管理员都能暂停、继续、取消和删除本人的作业。暂停后允许已派发的块完成；取消后不能继续；删除会释放对应镜像内容。管理员对他人作业的故障注入仍使用精确到单次尝试的 PID 终止接口。

### 复测

以下命令在仓库根目录运行。HTTP 对照需用户 systemd、cgroup v2 及至少两个可用逻辑 CPU。横向实验还需 libvips-tools 和 time。

```bash
python3 course/memory_trace.py --output course-runtime/memory-trace.json
python3 course/memory_acceptance.py --rounds 3 --output course-runtime/memory-ablation.json
python3 course/pause_restart_check.py
python3 course/whole_image_baseline.py --output course-runtime/memory-whole.json
```

[指标矩阵、故障矩阵与虚拟页实验](MEMORY_REVIEW.md)

### 资源路由与故障恢复

四用户持续负载与分块对照（已离线归档）记录了三种路由及单图前沿复核。管理员在「内存与资源」的「性能对照」选择四用户实验，点击配置查看普通完成与急件首派 P95、吞吐和公平性。自动路由会参考实时在途作业数。默认 `--calibration observe` 采集本实例的耗时，但不修改历史评分。显式 `--calibration apply` 启用限幅修正，`--no-online` 冻结为原有单图策略。实时页显示学习进度，校准不跨 Web 重启。课堂请保留至少 4 个真实执行端，并使用能展示多块同时执行的算例。

当前 P1 实验与复现（已离线归档）覆盖 864 次校准和 2160 次配对验收。管理员在「内存与资源」的「性能对照」查看归档的三种目标与四档执行端，用样本范围和前沿判据筛选。实测选择优先于下方历史 P0 规则，缺少匹配记录、压力保护及 GPU 候选保留原路径。

进程与校验报告（已离线归档）覆盖常驻计算、CPU 与内存、六组故障和五种算子的逐像素验证。重建 afserver、afrender、af-image-worker、af-image-fs 后可在 Linux 运行

```bash
IMAGE_LAB_BACKEND=cpu python3 course/console_cluster.py --demo --route auto --goal balanced --workers 4 --compute auto --png auto
```

管理员在「内存与资源」调整自动分块目标。可选 `eco`、`balanced`、`performance`。应用后新作业使用新目标，已派发的块不会被强停。启用自动路由时默认 `--compute auto`，用本地实测表选择作业级并发上限、分块和进程复用。原有 legacy 路由默认 `--compute isolated`，每次启动独立进程。`resident` 仅复用明确选为 CPU 的任务进程。CUDA 路径继续独立。PNG 支持 `auto`、`fast`、`compact`、`store`，均无损。默认使用新传输，`--legacy-io` 用于原路径对照。完成后选择「校验成品」，服务重新读取原始上传文件，独立复算并报告有差异的像素数量。

P0 单图实验（已离线归档）记录各阶段耗时与 1/2/4/8 端横向对照。管理台启动器默认开启任务通知，`--legacy-heartbeat` 可单独回退至定时心跳。P0 的自动路由对长边不超过 1024 的图片使用一个任务。在资源充足、没有观察到排队积压时，灰度和反色可放宽至 2048。多用户课堂演示若要稳定展示分块，请保留默认 legacy 路由。

在上述构建环境中，用 `IMAGE_LAB_BACKEND=cpu python3 course/console_cluster.py --demo --workers 4 --route auto` 强制 CPU 并自动选块长。CUDA 构建可改用 `IMAGE_LAB_BACKEND=auto`。打开管理员的「内存与资源」查看 CPU、内存、显存、槽位和恢复记录。自动模式会提前开启首批槽位。已登记作业不改块长。手动设置槽位优先。默认 `--route legacy` 仍使用原来的尺寸规则。`--scheduler adaptive` 单独决定队列中下一个派发的图块。

启动器先校验镜像，再拉起调度器、执行端和 Web。单个子服务异常退出时会有限重启。整组恢复需要外部托管，可参考 [systemd 用户服务示例](imagenexus.service.example)。这是独立服务，使用正式设密流程。按实际位置修改工作目录和 PATH，确认端口与私有存储目录独享，再将模板作为用户单元安装。模板开启异常退出保护、1 GiB 硬限额和 768 MiB 应用软预算。服务组异常退出后用单槽 CPU 恢复。检查日志、内存和镜像后，在停止服务并确认目录无其他实例占用的前提下，为同一启动命令临时加一次 `--reset-protection` 解除保护。不要永久保留此参数。

详见[资源路由、故障验收和复现命令](RESOURCE_ROUTING.md)。

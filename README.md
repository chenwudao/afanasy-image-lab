# TileFlow 图块工坊

**在一台 Linux 主机上，让多名用户并行处理图片，并在计算进程退出后只重算未提交的图块。**

假设甲提交一批照片，乙随后提交一张急件。四个工作进程都在忙，下一块应该交给谁？如果其中一个进程突然退出，已经算好的图块还能保留吗？TileFlow 把这些决定展示在就绪队列、图块画布和进程时间线上。用户可以下载最终 PNG，也能用原图独立复算，检查成品是否有错误像素。

[快速启动](#快速启动) · [实验中心与作业记录](#实验中心与作业记录) · [系统架构](#系统架构) · [实测结果](#实测结果) · [课设核对表](course/REVIEW_941e101d.md)

## 核心功能

| 能力 | 实际体验 | 对应的操作系统机制 |
|---|---|---|
| 多用户图像处理 | 网页和终端共用认证 HTTP 接口。可批量上传 PNG、JPEG，选择普通或急件，暂停、继续、取消和下载自己的作业 | 会话、权限、共享资源与准入控制 |
| 五种算子 | 灰度、反色、5×5 高斯、Sobel、3×3 中值滤波。卷积从原图读取跨块邻域 | 数据并行、边界处理 |
| 可观察的调度 | 每个执行端同时处理一块。默认高优先级先派，同级 FIFO，运行中的块继续完成。另有加权、短作业、公平、老化、自适应及全局 FIFO 对照 | 非抢占调度、等待与公平性 |
| 局部故障恢复 | 管理员可终止一次计算，追踪旧 PID、重新入队和新尝试。重试不会重复计入完成数 | 进程回收、尝试号校验、检查点 |
| 自建文件系统 | 原图、解码输入、作业描述、正式块与成品写入 `disk.img`。可查用户用量、inode、首块和文件占用 | 目录、位图、块分配与回收、CRC、备份恢复 |
| 资源配置 | 自动模式依据 CPU、内存余量、积压和历史测量选择网格、并发数和进程复用。手动模式逐项覆盖参数 | CPU 亲和性、共享内存、地址空间、LRU / FIFO / Clock |
| 实验回放 | 六大维度、八组核心实验，可看归档数据、对照急件和普通等待，也能运行八项隔离自测 | 可复现实验、服务质量与调度公平性 |
| 独立校验 | 用原图和算子定义复算全部像素。曾在文件 CRC 正确的成品中检出人为改变的 1 个像素 | 区分存储完整性与计算正确性 |

CPU 是默认计算路径。高斯和 Sobel 另有可选 CUDA 实验，支持在常驻进程中复用上下文与显存缓冲。[查看 GPU 与 CPU 对照](course/P3_CONTROL.md)

## 快速启动

### 1. 构建 Linux 程序

在仓库根目录、同一个 Bash 终端中执行。以下面向 Ubuntu 22.04 / 24.04 或启用 Linux 环境的 WSL2。基础演示无需 NVIDIA 显卡。

```bash
sudo apt-get update
sudo apt-get install -y build-essential cmake python3-dev python3-flask python3-opencv \
  python3-numpy python3-pil python3-requests libsqlite3-dev libssl-dev libzip-dev libpng-dev zlib1g-dev

export AF_GUI=NO AF_POSTGRESQL=NO AF_OSTYPE=linux
build=$(mktemp -d)
cmake -S afanasy/src/project.cmake -B "$build/af/build/native" -DBUILD_TESTING=OFF
cmake --build "$build/af/build/native" --target afserver afrender af-image-worker af-image-fs -j4
for name in afserver afrender af-image-worker af-image-fs; do
  binary=$(find "$build" -type f -name "$name" -executable -print -quit)
  test -n "$binary" || { echo "找不到 $name"; break; }
  export PATH="$(dirname "$binary"):$PATH"
done
which afserver afrender af-image-worker af-image-fs
```

### 2. 启动四端课堂演示

```bash
IMAGE_LAB_BACKEND=cpu /usr/bin/python3 course/console_cluster.py \
  --demo --workers 4 --grid 2x2 --pipeline fast --compute resident --scheduler priority
```

打开 [本机工作台](http://127.0.0.1:8080)。建议用普通窗口和无痕窗口分别登录管理员与普通用户。若已保存过管理员全局设置，先在「设置」核对实际生效的参数。退出服务可在启动终端按 Ctrl+C。

| 角色 | 新演示库账号 | 演示密码 | 权限 |
|---|---|---|---|
| 管理员 | `manager1`、`manager2` | `123456` | 查看全局作业、执行端与磁盘用量，注入故障，运行验收，管理服务器参数 |
| 普通用户 | `user1` 至 `user4` | `123456` | 提交和管理自己的作业，查看个人文件，设置个人并发上限和分块偏好 |

这些口令仅用于本机演示。演示库位于 `~/.local/share/tileflow-demo`，再次启动会保留数据。普通实例使用独立的 `IMAGE_LAB_ROOT` 和一次性 `setup-code`，请按[初始化说明](course/README.md)设置密码。不要向公网暴露演示服务或原生调度端口。

### 3. 提交第一张图片

选择仓库中的 [Kodak 鹦鹉样图](dataset/kodim23.png)，在「图像处理」选择高斯模糊并提交。完成后点击「校验成品」和「下载 PNG」。管理员可在「实验中心 → 系统自测与记录」点「启动样图演示」观察较慢的计算过程，便于选中忙碌 PID。

也可从仓库根目录另开终端，使用同一服务。

```bash
python3 course/image_cli.py --profile alice login user1
python3 course/image_cli.py --profile alice submit dataset/kodim23.png --operation gaussian --priority high
# 将 JOB_KEY 替换为提交返回的 key
python3 course/image_cli.py --profile alice watch JOB_KEY --preview
python3 course/image_cli.py --profile alice download JOB_KEY result.png
```

## 实验中心与作业记录

普通用户在「图像处理」上传和校验图片。工作台显示本次提交和当前处理的任务，重新打开页面后，从「我的作业」找回以前的成品和暂停的作业。管理员从「全部作业」查看常规作业，从「实验回放与系统自测」进入实验中心。测试镜像中的作业只在实验中心内查看。

| 页面 | 可以做什么 |
|---|---|
| 图像处理 | 上传图片、查看图块并管理自己的任务。管理员还可观察工作进程和队列 |
| 我的作业 / 全部作业 | 查找以往作业，按所有权继续处理、下载或删除 |
| 实验中心 → 实验回放 | 选择[六大维度与八组核心实验](course/STUDIO.md)，筛选多用户场景。播放、单步和拖动仅浏览已有数据，不启动计算进程 |
| 实验中心 → 系统自测与记录 | 查看条件、启动隔离实验、查看本机历史结果和完整执行记录 |
| 内存与资源 | 当前占用了多少资源？换一个并发上限或优化目标会有什么影响？「性能对照」展示归档实验 |
| 文件系统 | 哪个用户、哪份作业占用了哪些文件和数据块？ |
| 设置 | 哪些参数交给系统自动决定？哪些由管理员或本人手动限定？ |

**第一次建议运行「终止一个进程并重派」。**

1. 管理员进入「实验中心 → 系统自测与记录」，点该项目旁的「运行」。系统会在独立测试目录中启动真实进程，使用固定图片和参数。无需提前上传图片。
2. 查看「测试情形」和「通过条件」。等待「测试结果」显示通过或失败。第一次进入时「还没有本机测试记录」表示还没有运行测试。
3. 读结果表。一次[实际验收](course/evidence/941e101d/recovery.json)中，图块 1 的 PID 524 退出，PID 559 接手，正式提交 1 次。PID 会变化，判断依据是失败块重新派发、已提交块保留、每块仅正式提交一次且成品正确。
4. 点「查看重派」进入本轮自测作业，查看故障图块的执行历史。点「本轮测试结果」返回自测页。若未通过，先展开「完整执行记录」，再核对失败的断言和对应图块。

| 验收项目 | 最值得看的证据 |
|---|---|
| 四用户错峰竞争 | [严格优先、老化和加权轮转](course/results/competition.json)，对照急件首派、普通等待超过阈值的数量和同级公平性 |
| 急件插队与进程故障 | [甲交 16 张，乙交 1 张急件](course/results/joint.json)，管理员终止忙碌进程，核对保留、重派和排空 |
| 图片分块与像素校验 | 65×63 图片末块只有 1×63 像素，拼接后差异像素仍为 0 |
| 四进程与优先级 | [前六次派发](course/evidence/941e101d/priority.json)依次为四个普通块、两个急件块；在跑的普通块未被打断 |
| 终止一个进程并重派 | 管理员接口和 Linux 信号各测一次，核对旧、新 PID 和正式提交次数 |
| 镜像满盘与重启导出 | 空间不足时不误报成功，释放空间可重试，重启后成品仍可导出 |
| 双客户端并发与权限 | 两个账号都能取回自己的图片，跨账号读取被拒绝 |
| 1 / 2 / 4 / 8 执行端负载对照 | 同一批作业比较 FIFO 和严格优先，关注整批用时、高优首派和吞吐，整个测试需要数分钟 |

四端负载的一次[实测](course/evidence/941e101d/load.json)中，严格优先把高优首派中位等待从 7.97 秒降到 0.64 秒，整批时间从 12.49 秒变成 12.98 秒。优先级改变了先服务谁。这组每个条件只测一轮，不能据此判断最大吞吐。

预设是可重跑的固定场景。它们不自动继承主工作台的全部自定义参数，也不等同于刚上传图片的校验报告。**只想验证自己的一张图时，直接在工作台点「校验成品」。**

## 系统架构

```mermaid
flowchart TD
    A[网页和终端] --> B[HTTP 接入和原生授权]
    B --> C[作业规划和资源预算]
    C --> D[就绪队列与 C++ 调度策略]
    D --> E[Linux 工作进程池]
    E --> F[按尝试封存的共享输出]
    F --> G[后台批量提交]
    G --> H[(自建 inode 镜像)]
    H --> I[PNG 导出与独立像素校验]
    E -->|未提交的尝试失败| D
    H -->|已提交的检查点| C
```

上图展示 fast 路径。一个 Worker 同一时间计算一块。共享输出写完后封存，后台写入器核对作业键、块号、尝试号及长度。只有镜像事务成功，系统才将图块计为已完成。计算进程退出时可换 PID 重派；用户点「取消」则结束该作业。暂停允许已派发的块完成，继续时保留正式块。

| 代码入口 | 职责 |
|---|---|
| [作业规划](course/placement.py)、[服务器配置](course/hardware_plan.py) | 结合硬件、进程预算、用户偏好和历史样本选布局 |
| [调度策略](afanasy/src/image_lab/dispatch_policy.h)、[运行时适配](course/cluster_driver.py) | 就绪块选择、原生任务登记、执行端控制 |
| [计算进程](afanasy/src/image_lab/worker.cpp)、[共享输出](afanasy/src/image_lab/shared_output.h) | 读取原图邻域、处理像素、传递封存的内存文件 |
| [后台提交](afanasy/src/server/image_writer.h)、[文件系统](afanasy/src/image_lab/inode_fs.cpp) | 合并事务、块分配与回收、校验、恢复 |
| [权限校验](afanasy/src/image_lab/web_access.cpp)、[Web 服务](course/web.py)、[前端](afanasy/browser/image_lab/) | 账号权限、上传准入、图像解码、事件与交互 |

<details>
<summary>查看文件系统界面示例</summary>

![不同用户的磁盘占用与作业文件明细](course/evidence/941e101d/storage.png)

</details>

## 实测结果

同一台已预热的四核四端服务，四种布局轮换四轮。下表为 HTTP 上传到下载完成的中位数，单位为毫秒。CPU 核心组按 WSL2 可见拓扑选择。样本较少，接近的结果应结合轮间波动判断。

| 输入与操作 | 整图 | 两块 | 四块 | 八块 |
|---|---:|---:|---:|---:|
| 1792×1580 中值滤波 | 520.8 | 419.0 | **361.9** | 383.2 |
| 1792×1195 高斯模糊 | 516.3 | 456.5 | **429.6** | 485.8 |
| 1792×1195 反色 | 433.4 | 420.4 | 424.1 | 453.1 |

中值滤波切成四块后，整张图的完成时间缩短约 31%。反色每像素工作较少，拆到八块反而更慢。多用户场景还要权衡队列等待、内存峰值与失败后的重算范围。

- [CPU 与 Worker 交叉矩阵](course/results/p15-matrix.md)及[共享输出、后台提交和常驻库对照](course/P15_RESULTS.md)
- [真实照片、文档、截图与帕累托前沿](course/P1_RESULTS.md)及[四用户持续负载](course/CONTINUOUS_LOAD.md)
- [虚拟内存、块缓存和故障矩阵](course/MEMORY_REVIEW.md)及[资源设置和 GPU 实验](course/P3_CONTROL.md)
- [实验复现与早期对照](course/EVALUATION.md)、[调研](course/SYSTEM_REVIEW.md)、[后续计划](course/NEXT_STEPS.md)

## 使用边界与来源

TileFlow 是单机 Linux 用户态课程项目。Linux 负责 CPU 时间分配，项目负责把就绪图块派给空闲进程。C++ 实现原生调度、图像计算、权限检查与文件系统；Python、Flask 和 OpenCV 承担 HTTP 接入、配置、解码、编排及验证。运行时复用 [CGRU/Afanasy 基线](https://github.com/CGRU/cgru/tree/a51c6e393567ec61e996810c43c72fa87bfba0bf) 的服务进程、执行端及任务通信。参见[上游说明](https://github.com/CGRU/cgru/blob/a51c6e393567ec61e996810c43c72fa87bfba0bf/README.md)、[许可证](LICENSE.txt)和[样本来源](dataset/README.md)。

上传请求默认最多 16 MiB，解码最多 16,777,216 像素。原始尺寸符合限制仍可能遇到空间不足，镜像还要存储解码像素、正式块和成品。默认新镜像为 64 MiB。故障测试覆盖工作进程、服务重启和模拟断写，真实整机断电恢复仍待验证。

## 四人团队分工

成员姓名确定后替换 A–D。全员共同进行需求分析、接口评审、测试、优化及英文报告撰写。

| 成员 | 主责与接口 | 独立交付与验收 |
|---|---|---|
| A · 技术负责人 | 统筹集成；负责 afserver/afrender 对接、IPC、四进程管理、优先级调度和回收重派。向 D 输出事件，与 B 约定提交确认。 | 用四个真实 PID 演示非抢占优先级与同级 FIFO。分别从界面和终端终止忙碌进程，验证新尝试接手。 |
| B · 文件系统与持久化 | 实现 inode 镜像、目录与块分配、结果提交、LRU 和一致性备份。与 A 共同负责崩溃续跑。 | 独立初始化和重开镜像，验证空间耗尽、部分写入、缓存对比和备份还原。提供三个崩溃时点的恢复记录。 |
| C · 图像与实验 | 实现分块、C++ 像素运算、拼图及串行参考。与 A 定义图块载荷，与 B 定义结果格式。设计调度对比负载。 | 用非整除尺寸及边缘块测试逐像素比较，整理可复现的作业参数、策略数据及环境说明。 |
| D · 客户端与可视化 | 接入双角色页面和服务端权限检查；实现图块画布、进程时间线、尝试详情与下载。与 A 对齐事件，与 B、C 对齐像素预览。 | 双会话演示并发与权限隔离，通过画布追踪同一图块两次尝试，整理运行指引与英文答辩材料。 |

## 参考资料

- [Afanasy Web GUI](https://cgru.readthedocs.io/en/latest/afanasy/webgui.html) 与 [执行端及缩略图](https://cgru.readthedocs.io/en/latest/afanasy/render.html)
- [Flamenco 单图分块与合并脚本](https://flamenco.blender.org/third-party-jobs/single-image/single_image_render.js)
- [xv6 磁盘镜像布局](https://github.com/mit-pdos/xv6-riscv/blob/riscv/mkfs/mkfs.c) 与 [MIT MapReduce 故障实验](https://pdos.csail.mit.edu/6.5840/labs/lab-mr.html)

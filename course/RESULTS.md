# Linux 原生实测 · 2026-12-08

每一节来自一份原始运行记录。各轮分别列出；图取该文件中首个数据完整、通过校验的配对轮次。失败或未完成的试验请结合原始 JSON 解读。

Debian 13，Linux 6.18.64，GCC 14.2，Python 3.12，进程可用 CPU 集合为 0–8。各组使用独立的原生 afserver/afrender、镜像和端口，演示延时为 0。主机同期还有其他回归任务，时间只用于解释本轮输入和环境。命令与指标定义见[实验说明](EVALUATION.md)。

| 实测问题 | 结果与适用条件 |
|---|---|
| 多几个执行端是否有收益 | 同一张 130×150 图片固定为四块，两轮中 1 / 2 / 4 个执行端分别约用 8.0 / 4.0 / 2.0 秒。这组输入恰好有四个独立块，未用于确定其他负载的最佳数量。 |
| 小块、自适应和整图怎么取舍 | 769×641 单图反色，三轮整批中位数为整图 2.054 秒、固定块 72.398 秒、自适应 22.166 秒。它们产生 1 / 143 / 42 个任务。在此单图轻算子上，派发和提交额外图块的成本明显。 |
| 缓存节省了什么 | 四块小图上的 0 / 64 块缓存对照，数据 pread 由 420 减到 103。两轮整图耗时差都在数毫秒以内。 |
| 急件提前了多少 | 两个登录用户、四端、急件入队时尚有 32 个普通块等待。FIFO / 严格优先级的高优首派等待中位数为 18.143 / 2.013 秒，普通作业上传至下载校验的中位数为 15.267 / 19.420 秒。每策略一轮。 |
| 靠近完成时遇到一次故障 | 三轮均在 8/9 块已提交时干预。块重试多算 4,096 像素，整图重跑多算 36,864 像素。退出至目标成品的中位数各为 3.901 / 7.905 秒；9 个实验臂共比对 419,526 个输出像素，差异为零。 |
| 能维持的最大到达率 | 两档到达率、每档 7 秒、每个策略一轮，共 22 份作业通过 HTTP 下载校验。该观测不足以判定持续吞吐边界，须扩大时窗并重复。 |

## 负载与并行度 · scheduling

原始记录 `workload-p3ed9ako/workload-results.json`

| 轮 | 负载 | 策略或档位 | 执行端 | 验证通过作业 | 计划作业 | 整批 ms | 有效 MPix/s | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | granularity-one | fifo | 4 | 1 | 1 | 32226 | 0.0081 | 通过 |
| 1 | granularity-one | priority | 4 | 1 | 1 | 32218 | 0.0081 | 通过 |
| 1 | granularity-four | fifo | 4 | 4 | 4 | 32212 | 0.0081 | 通过 |
| 1 | granularity-four | priority | 4 | 4 | 4 | 32283 | 0.0081 | 通过 |
| 1 | granularity-sixteen | fifo | 4 | 16 | 16 | 32245 | 0.0081 | 通过 |
| 1 | granularity-sixteen | priority | 4 | 16 | 16 | 32251 | 0.0081 | 通过 |

```mermaid
xychart-beta
    title "块长 64 · 共 64 块 · 第 1 轮 · 4 执行端 · fifo"
    x-axis ["1 job", "4 jobs", "16 jobs"]
    y-axis "整批秒数" 0 --> 34
    bar [32.2260, 32.2120, 32.2450]
```

## 负载与并行度 · cache / workers

原始记录 `workload-q9q6f5ii/workload-results.json`

| 轮 | 负载 | 策略或档位 | 执行端 | 验证通过作业 | 计划作业 | 整批 ms | 有效 MPix/s | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | size-small | workers-1 | 1 | 1 | 1 | 8020 | 0.0024 | 通过 |
| 1 | size-small | workers-2 | 2 | 1 | 1 | 4019 | 0.0049 | 通过 |
| 1 | size-small | workers-4 | 4 | 1 | 1 | 2015 | 0.0097 | 通过 |
| 2 | size-small | workers-2 | 2 | 1 | 1 | 4023 | 0.0048 | 通过 |
| 2 | size-small | workers-4 | 4 | 1 | 1 | 2020 | 0.0097 | 通过 |
| 2 | size-small | workers-1 | 1 | 1 | 1 | 8030 | 0.0024 | 通过 |
| 1 | size-small | cache-0 | 4 | 1 | 1 | 2017 | 0.0097 | 通过 |
| 1 | size-small | cache-64 | 4 | 1 | 1 | 2015 | 0.0097 | 通过 |
| 2 | size-small | cache-64 | 4 | 1 | 1 | 2016 | 0.0097 | 通过 |
| 2 | size-small | cache-0 | 4 | 1 | 1 | 2017 | 0.0097 | 通过 |

各档使用相同观测设置时，可比较下表的资源成本。

| 轮 | 负载 | 档位 | 采样峰值 RSS MiB | 采样峰值 FD | 写锁累计等待 ms | 缓存命中次数 | 数据 pread | 元数据 pread |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | size-small | workers-1 | 36.3086 | 15 | 0.0126 | 317 | 103 | 84 |
| 1 | size-small | workers-2 | 54.0977 | 23 | 4.1106 | 317 | 103 | 84 |
| 1 | size-small | workers-4 | 89.4688 | 39 | 0.0186 | 317 | 103 | 84 |
| 2 | size-small | workers-2 | 54.0977 | 22 | 0.0148 | 317 | 103 | 84 |
| 2 | size-small | workers-4 | 89.4883 | 38 | 2.5041 | 317 | 103 | 84 |
| 2 | size-small | workers-1 | 36.5664 | 15 | 0.0158 | 317 | 103 | 84 |
| 1 | size-small | cache-0 | 89.5117 | 38 | 0.0134 | 0 | 420 | 84 |
| 1 | size-small | cache-64 | 89.6445 | 38 | 0.3009 | 317 | 103 | 84 |
| 2 | size-small | cache-64 | 89.6562 | 40 | 12.9928 | 317 | 103 | 84 |
| 2 | size-small | cache-0 | 89.6758 | 38 | 0.0129 | 0 | 420 | 84 |

| 轮 | 负载 | 基线 | 对照 | 整批加速比 | 并行效率 | 配对判定 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | size-small | workers-1 | workers-2 | 1.9955 | 0.9978 | 通过 |
| 1 | size-small | workers-1 | workers-4 | 3.9801 | 0.995 | 通过 |
| 2 | size-small | workers-1 | workers-2 | 1.996 | 0.998 | 通过 |
| 2 | size-small | workers-1 | workers-4 | 3.9752 | 0.9938 | 通过 |

## 负载与并行度 · tiling

原始记录 `workload-woq86kwq/workload-results.json`

| 轮 | 负载 | 策略或档位 | 执行端 | 验证通过作业 | 计划作业 | 整批 ms | 有效 MPix/s | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | tile-threshold | whole-image | 4 | 1 | 1 | 2066 | 0.2386 | 通过 |
| 1 | tile-threshold | fixed | 4 | 1 | 1 | 72382 | 0.0068 | 通过 |
| 1 | tile-threshold | adaptive | 4 | 1 | 1 | 22166 | 0.0222 | 通过 |
| 2 | tile-threshold | fixed | 4 | 1 | 1 | 72484 | 0.0068 | 通过 |
| 2 | tile-threshold | adaptive | 4 | 1 | 1 | 22279 | 0.0221 | 通过 |
| 2 | tile-threshold | whole-image | 4 | 1 | 1 | 2054 | 0.24 | 通过 |
| 3 | tile-threshold | adaptive | 4 | 1 | 1 | 22154 | 0.0223 | 通过 |
| 3 | tile-threshold | whole-image | 4 | 1 | 1 | 2052 | 0.2402 | 通过 |
| 3 | tile-threshold | fixed | 4 | 1 | 1 | 72398 | 0.0068 | 通过 |

各档使用相同观测设置时，可比较下表的资源成本。

| 轮 | 负载 | 档位 | 采样峰值 RSS MiB | 采样峰值 FD | 写锁累计等待 ms | 缓存命中次数 | 数据 pread | 元数据 pread |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | tile-threshold | whole-image | 83.6328 | 30 | 0.0089 | 640 | 1092 | 24 |
| 1 | tile-threshold | fixed | 96.0664 | 94 | 119.0397 | 4543 | 57555 | 2864 |
| 1 | tile-threshold | adaptive | 94.1875 | 55 | 14.8158 | 2341 | 18444 | 844 |
| 2 | tile-threshold | fixed | 93.2812 | 95 | 250.3847 | 4543 | 57555 | 2864 |
| 2 | tile-threshold | adaptive | 93.1836 | 55 | 59.8952 | 2341 | 18444 | 844 |
| 2 | tile-threshold | whole-image | 83.6172 | 30 | 0.0088 | 640 | 1092 | 24 |
| 3 | tile-threshold | adaptive | 97.8516 | 66 | 53.009 | 2341 | 18444 | 844 |
| 3 | tile-threshold | whole-image | 83.707 | 30 | 0.0082 | 640 | 1092 | 24 |
| 3 | tile-threshold | fixed | 101.4531 | 95 | 329.342 | 4543 | 57555 | 2864 |

## 双用户 HTTP · 混合优先级

原始记录 `http-7jw1ool1/results.json`

用户总时长从客户端开始上传到下载并校验像素为止。表中等待和总时长取组内中位数。

| 轮 | 调度 | 分组维度 | 分组 | 校验通过 | 计划作业 | 首派等待 ms | 用户总时长 ms | 整轮判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | fifo | priority | high | 2 | 2 | 18142.5 | 20862.0245 | 通过 |
| 1 | fifo | priority | normal | 2 | 2 | 5046.5 | 15267.181 | 通过 |
| 1 | fifo | owner | alice | 2 | 2 | 9576 | 16077.2755 | 通过 |
| 1 | fifo | owner | bob | 2 | 2 | 13613 | 20051.93 | 通过 |
| 1 | priority | priority | high | 2 | 2 | 2012.5 | 4924.994 | 通过 |
| 1 | priority | priority | normal | 2 | 2 | 6037 | 19419.603 | 通过 |
| 1 | priority | owner | alice | 2 | 2 | 7545.5 | 15275.634 | 通过 |
| 1 | priority | owner | bob | 2 | 2 | 504 | 9068.963 | 通过 |

```mermaid
xychart-beta
    title "双用户按优先级分组 · 第 1 轮"
    x-axis ["FIFO normal", "FIFO high", "Priority normal", "Priority high"]
    y-axis "用户总时长中位数（秒）" 0 --> 22
    bar [15.2672, 20.8620, 19.4196, 4.9250]
```

## 双用户 HTTP · 到达率阶梯

原始记录 `http-zz_g98zw/results.json`

用户总时长从客户端开始上传到下载并校验像素为止。表中等待和总时长取组内中位数。

| 轮 | 调度 | 分组维度 | 分组 | 校验通过 | 计划作业 | 首派等待 ms | 用户总时长 ms | 整轮判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | fifo | priority | high | 6 | 6 | 2 | 2252.108 | 通过 |
| 1 | fifo | priority | normal | 5 | 5 | 3 | 2247.281 | 通过 |
| 1 | fifo | owner | alice | 6 | 6 | 3 | 2255.614 | 通过 |
| 1 | fifo | owner | bob | 5 | 5 | 2 | 2242.708 | 通过 |
| 1 | priority | priority | high | 6 | 6 | 2 | 2248.3735 | 通过 |
| 1 | priority | priority | normal | 5 | 5 | 2 | 2254.077 | 通过 |
| 1 | priority | owner | alice | 6 | 6 | 2 | 2252.689 | 通过 |
| 1 | priority | owner | bob | 5 | 5 | 2 | 2244.829 | 通过 |

```mermaid
xychart-beta
    title "双用户按优先级分组 · 第 1 轮"
    x-axis ["FIFO normal", "FIFO high", "Priority normal", "Priority high"]
    y-axis "用户总时长中位数（秒）" 0 --> 3
    bar [2.2473, 2.2521, 2.2541, 2.2484]
```

各阶段均按实际观测窗口计算吞吐，结束后排空的作业另计。

| 轮 | 调度 | 计划作业/s | 发起作业/s | 完成校验作业/s | 期初积压作业 | 期末积压作业 | 期初就绪块 | 期末就绪块 | 该档判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | fifo | 0.5 | 0.5714 | 0.4286 | 0 | 1 | 0 | 0 | inconclusive |
| 1 | fifo | 1 | 1 | 0.8571 | 1 | 2 | 0 | 0 | kept_up |
| 1 | priority | 0.5 | 0.5714 | 0.4286 | 0 | 1 | 0 | 0 | inconclusive |
| 1 | priority | 1 | 1 | 0.8571 | 1 | 2 | 0 | 0 | kept_up |

fifo 的持续吞吐界限：现有轮次不足以确定边界。

priority 的持续吞吐界限：现有轮次不足以确定边界。

## 故障恢复

原始记录 `fault-ablation-5ihsuoea/fault-ablation.json`

三组在目标图同样的提交进度进行干预。邻居作业周转从其入队计至成品就绪。无故障组没有退出时刻。

| 轮 | 恢复策略 | 额外执行块 | 额外计算像素 | 废弃的已提交块 | 退出至成品 ms | 邻居作业周转 ms | 整批 ms |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | no_fault | 0 | 0 | 0 | — | 4045 | 9068 |
| 1 | tile_retry | 1 | 4096 | 0 | 3928 | 4079 | 9101 |
| 1 | whole_image | 9 | 36864 | 8 | 7905 | 4023 | 13081 |
| 2 | tile_retry | 1 | 4096 | 0 | 3901 | 4049 | 9076 |
| 2 | whole_image | 9 | 36864 | 8 | 7914 | 4026 | 13087 |
| 2 | no_fault | 0 | 0 | 0 | — | 4049 | 9074 |
| 3 | whole_image | 9 | 36864 | 8 | 7893 | 4024 | 13083 |
| 3 | no_fault | 0 | 0 | 0 | — | 4048 | 9073 |
| 3 | tile_retry | 1 | 4096 | 0 | 3889 | 4043 | 9062 |

```mermaid
xychart-beta
    title "同一故障点 · 第 1 轮"
    x-axis ["no_fault", "tile_retry", "whole_image"]
    y-axis "额外计算像素" 0 --> 38708
    bar [0.0000, 4096.0000, 36864.0000]
```

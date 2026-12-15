"""Fixed verification workloads. Kept independent of native libraries for plan previews."""
EXPERIMENTS = {
    "contention": ("pairs", 24, 4, 200),
    "paging": ("frames", 3, 1, 8),
    "blocks": ("blocks", 2, 1, 4),
    "snapshot": ("sizeMiB", 32, 16, 128),
    "restart": ("point", "all", "computing", "before-confirm", "before-stitch"),
}

PRESETS = {
    "contention": ("死锁策略对照", "死锁处理", "两个线程申请同一组上传通道与登记锁，在三档反向申请比例下对比银行家算法与检测回退。", "两种策略均完成全部请求，检查回退、重复提交与资源归还。"),
    "paging": ("虚拟页置换", "内存", "用户态页表以 4 KiB 页处理同一张灰度图，比较 FIFO、LRU、Clock 和离线 OPT。", "核对缺页、脏页写回和反色像素。不是 Linux 内核换页。"),
    "blocks": ("文件块缓存", "存储", "在独立 disk.img 上用相同访问串比较 LRU、FIFO、Clock。", "核对命中率、数据 pread 次数及 CRC32。"),
    "snapshot": ("在线镜像备份", "存储", "作业在途时备份到独立镜像并恢复。", "已完成 PNG 哈希一致，在途作业仅保留已提交块。"),
    "restart": ("调度服务崩溃续跑", "恢复", "仅终止隔离测试服务器，检查不同提交边界。", "只重算缺块，已提交内容不变，逐像素一致。"),
    "baseline":("固定照片性能对照","核心","4 人处理 120 张不同实拍照片，固定 256×192、高斯模糊和 128 像素分块。对比 1、2、4、8 端。",
                "每档三轮，每轮 120 张逐像素正确且无重复提交。需要 systemd 用户会话。"),
    "shares":("全局名额借用与收回","核心","总上限 4，分别让急件和普通图占满，再由另一类申请。验证归还名额时的等候保护。",
              "空闲可借满，竞争时另一类能获得释放的名额，重试不重复计数。"),
    "competition": ("四用户错峰竞争", "调度与公平性",
                    "两人各交 4 张普通图，另两人分四波交急件。对照严格优先、等待老化和加权轮转。",
                    "每种策略都应完成 16 张图，像素一致且没有重复提交。普通首派等待达到 3 秒单列，不据此判定失败。"),
    "joint": ("急件插队与进程故障", "综合演示",
              "四端处理甲的 16 张普通图，乙加入急件，管理员终止一个正在计算的进程。",
              "17 张成品逐像素一致，已保存块不变，故障块仅重派一次，末尾队列清空。"),
    "images": ("图片分块与像素校验", "课程要求",
               "先看 384×256 鹦鹉图的 6×4 分块，再用雏菊和花窗检查半宽、窄边及单像素。",
               "对比整图计算结果，像素差应为 0，同时核对边缘块尺寸。"),
    "priority": ("四进程与优先级", "课程要求",
                 "赛车图切成 5×3。等四个 PID 同时计算，再提交鹦鹉和灯塔两个高优先级单块作业。",
                 "已运行的普通块继续执行。下两个空位按入队顺序派给高优先级作业。"),
    "recovery": ("终止一个进程并重派", "课程要求",
                 "向日葵照片切成 3×3。分别通过管理员接口和 Linux 信号，各终止一个计算 PID。",
                 "其他块继续运行。受影响的块重新入队，换 PID 后只提交一次，整张图最终完成。"),
    "storage": ("镜像满盘与重启导出", "课程要求",
                "用 64×64 自然照片测试独立镜像满盘、释放空间后的重试，以及正常重启导出。",
                "满盘时不增加完成数。腾出空间后提交成功，重启导出的 PNG 与重启前一致。"),
    "sessions": ("双客户端并发与权限", "课程要求",
                 "两个普通账号同时提交鹦鹉与灯塔，测试错误文件拒绝和跨账号访问。",
                 "错误输入不创建作业，两个有效作业都完成，普通账号只能查询和下载自己的作业。"),
    "load": ("1 / 2 / 4 / 8 执行端负载对照", "补充实验",
             "对同一批 20 个图块、4 个作业，用 1、2、4、8 个执行端分别跑同级短作业和同级 FIFO，各跑一轮。",
             "关闭演示延时，报告整批时间、吞吐和高优先级首派等待，自动核对成品。"),
}


GROUPS = {
    "T14": ("contention",),
    "T10": ("paging",), "T11": ("blocks",), "T12": ("snapshot",), "T13": ("restart",),
    "T01": ("baseline",), "T02": ("images",), "T03": ("load",),
    "T04": ("priority", "shares", "competition"), "T06": ("sessions", "storage"),
    "T07": ("recovery",), "T09": ("joint",),
}


def checks_for(category):
    return [dict(id=key, title=PRESETS[key][0], scenario=PRESETS[key][2],
                 expected=PRESETS[key][3]) for key in GROUPS.get(category, ())]


# Standalone checks are server-defined. The browser may choose an ID, never a command.
PRESETS.update({
    "banker": ("银行家算法与安全序列", "死锁处理", "两个请求分别申请上传通道和登记锁，比较可用量与最大需求。", "暂缓仍有空位但会进入不安全状态的申请，按安全序列完成两项请求。"),
    "waitgraph": ("等待图与循环检测", "死锁处理", "对比单向等待、双向等待和有可释放副本的多实例资源。", "只报告真实闭环，排除普通排队和可由第三方释放的等待。"),
    "deadlock": ("死锁自动解除与重试", "死锁处理", "仅在隔离测试内关闭预防，让两个线程按相反顺序申请上传通道和登记锁。", "检测循环，回退环内后等待的请求，唤醒另一方，再重试一次。两项均只提交一次并归还全部资源。"),
    "modes": ("同级调度策略对照", "调度与公平性", "在单个执行端上依次放入甲的三块普通件 A、乙的两块普通件 B、甲的四块急件 C。", "七种配置均遵守相同急件额度。核对同级派发次序、实际规则与每轮三份成品。"),
    "ownership": ("作业权限与队列上限", "课程要求", "在隔离实例按账号测试执行端调整、取消、删除与入队上限。", "核对普通用户越权拒绝、队列满载、账号隔离、取消清理和上传额度。"),
    "capacity": ("满盘审批与无损扩容", "持久化与容错", "独立的 8 MiB 镜像写满后分别拒绝和批准扩容。", "校验权限、已存 PNG、重新上传和同一请求重复确认。需要 systemd 用户会话。"),
    "resume": ("跨重启暂停与取消", "持久化与容错", "暂停计算，重启临时实例，检查已完成图块与取消操作。", "恢复后没有重复提交，已取消的作业不能继续。"),
    "verify": ("成品独立复算", "课程要求", "先校验正确成品，再改动一个像素并重建合法校验和。", "发现恰好一个差异像素，其他账号无法读取。"),
    "upload": ("上传失败与重试", "持久化与容错", "在独立实例检查错误图片、满盘和重试。", "失败不残留目录或提交记录，重试后成品正确。"),
    "instance_snapshot": ("整实例快照", "持久化与容错", "恢复临时实例的作业、数据库与文件，检查会话边界。", "活动时禁止恢复，旧会话失效，作业成品可读取。"),
    "resources": ("资源切换与磁盘扩容", "资源保护", "隔离服务在自动、手动模式间切换并迁移镜像。", "容量回退、运行中配置保护及旧成品均通过校验。"),
    "hardware": ("自动路由实机验证", "资源保护", "用实际 CPU 亲和性、服务预算与样图检查路由。", "推荐端数与实际配置一致，并记录每份作业的网格和执行端。"),
    "fallback": ("CUDA 故障回退", "资源保护", "需要 CUDA 及 image-filter.ptx。对照有、无内核文件的执行结果。", "GPU 异常时自动改用 CPU，结果逐像素一致。"),
    "oom": ("隔离内存压力与降级", "资源保护", "仅在 systemd 创建的 320 MiB 测试控制组中施加内存压力。", "降级至单执行端，比较保护前后的两份下载结果。"),
    "services": ("服务与提交边界恢复", "持久化与容错", "逐一验证常驻进程、执行端、调度器、Web、断连、整组退出和三个提交边界。", "九种故障后分别校验已存图块、提交计数及最终成品。"),
    "quota": ("急件额度与普通件保留位", "调度与公平性", "四端先占满普通块，再加入多块急件，按原生派发序号查看额度。", "竞争时最多三个急件并行，普通件获得保留位。没有普通件时可借满。"),
    "routing": ("自适应分块决策", "调度与公平性", "把同一张照片送入正式分块算法，对照不同执行端与内存条件。", "用固定资源快照复算布局，核对网格覆盖与并行上限。此项不测吞吐。"),
    "virtual": ("虚拟地址与按需分页", "内存与缓存", "映射 4096 页匿名内存，分两次写入，再丢弃、重读和解除映射。", "对照 Linux 的虚拟地址、常驻内存和缺页计数，丢弃后重读为零。"),
    "pool": ("共享原图与软预算", "内存与缓存", "使用独立的内存池，测试账号上限、回收、预留与拒绝。", "预算紧张时回收原图，拒绝超额请求，操作结束后归还预留。"),
    "lru": ("LRU 容量与读盘", "内存与缓存", "对四种缓存容量执行 AABACABACABDDDCA，用 strace 核对 pread64。", "16 次访问分别命中 0、3、7、12 次，校验和一致。"),
    "cache": ("LRU、FIFO 与 Clock", "内存与缓存", "三个访问序列分别在 0 至 4 块缓存上运行三种置换算法。", "45 组读回校验和正确，命中与数据读取次数之和等于访问次数。"),
    "memory": ("共享池实机对照", "内存与缓存", "在隔离服务组中关闭或开启 32 MiB 共享池，测试生命周期。需要 systemd 用户会话。", "核对成品与内存峰值，检查作业清理和预算保护。"),
    "backup": ("在线整盘备份与还原", "持久化与容错", "在另一个作业计算期间备份独立磁盘，并恢复到空目录。", "核对已完成作业目录、原图、各块和最终 PNG，未完成图像不能被发布。"),
    "integrity": ("损坏检测与检查点", "持久化与容错", "向临时镜像注入截断、内容损坏和不完整的检查点。", "拒绝损坏副本，并从有效检查点或备份恢复。"),
    "crash": ("调度服务崩溃续跑", "持久化与容错", "在计算中、确认前和拼接前终止隔离实例的调度进程并重启。", "只重算缺失图块，三个阶段各核对 9 块与整图像素。"),
})


TOPICS = {
    "进程管理": ("load", "baseline", "resources"),
    "进程调度": ("priority", "competition", "modes", "quota", "routing", "hardware"),
    "同步与互斥": ("shares", "sessions"),
    "死锁处理": ("banker", "waitgraph", "deadlock", "contention"),
    "内存管理": ("paging", "virtual", "pool", "memory", "oom"),
    "文件系统": ("blocks", "lru", "cache", "storage", "capacity", "integrity"),
    "故障恢复": ("recovery", "snapshot", "restart", "crash", "backup", "instance_snapshot", "resume", "upload"),
    "用户与权限": ("ownership",),
    "图像处理": ("images", "verify", "fallback"),
    "综合验证": ("joint", "services"),
}
TOPIC = {key: topic for topic, keys in TOPICS.items() for key in keys}


def standalone(key):
    title, _, scenario, expected = PRESETS[key]
    group = TOPIC[key]
    return dict(id=key, title=title, group=group, scenario=scenario, expected=expected)


# Keep GROUPS as the implicit defaults of previously exported plans.
OPTIONAL = {
    "T01": ("resources",), "T02": ("verify",), "T03": ("ownership",),
    "T04": ("modes", "quota", "banker", "waitgraph", "deadlock"),
    "T05": ("virtual", "pool", "memory", "oom", "lru", "cache"),
    "T06": ("capacity", "integrity", "upload"),
    "T07": ("crash", "backup", "resume", "instance_snapshot"),
    "T08": ("hardware", "routing", "fallback"), "T09": ("services",),
}

CORRECT, PERFORMANCE, RELIABLE = "功能正确性", "性能与效率", "稳定性与可靠性"
PURPOSES = (CORRECT, PERFORMANCE, RELIABLE)
TEMPLATE_CLASS = {
    "T01": (PERFORMANCE, "进程管理"), "T02": (PERFORMANCE, "图像处理"),
    "T03": (PERFORMANCE, "进程管理"), "T04": (PERFORMANCE, "进程调度"),
    "T05": (PERFORMANCE, "内存管理"), "T06": (PERFORMANCE, "文件系统"),
    "T07": (RELIABLE, "故障恢复"), "T08": (CORRECT, "进程调度"),
    "T09": (RELIABLE, "综合验证"), "T10": (PERFORMANCE, "内存管理"),
    "T11": (PERFORMANCE, "文件系统"), "T12": (RELIABLE, "故障恢复"),
    "T13": (RELIABLE, "故障恢复"), "T14": (PERFORMANCE, "死锁处理"),
}
CORE_CODE = {keys[0]: code for code, keys in GROUPS.items() if keys[0] in EXPERIMENTS}


def check_code(key):
    return CORE_CODE.get(key, "check-" + key)


def directory(templates):
    entries = {}
    for template in templates:
        code = template["code"]
        purpose, topic = TEMPLATE_CLASS[code]
        entries[code] = dict(code=code, title=template["plan"]["name"],
                             question=template["question"], purpose=purpose, topic=topic)
        for check in template["checks"]:
            key = check["id"]
            if key in CORE_CODE:
                entries[code]["check"] = key
                continue
            topic = TOPIC[key]
            purpose = CORRECT
            if key in ("load", "baseline", "competition", "lru", "cache", "memory"):
                purpose = PERFORMANCE
            elif topic == "故障恢复" or key in ("services", "joint", "oom", "fallback", "integrity"):
                purpose = RELIABLE
            entry = check_code(key)
            entries[entry] = dict(code=entry, title=check["title"], question=check["scenario"],
                                  purpose=purpose, topic=topic, check=key, parent=code)
    return sorted(entries.values(), key=lambda g: (PURPOSES.index(g["purpose"]),
                  list(TOPICS).index(g["topic"]), "parent" in g, g["code"]))

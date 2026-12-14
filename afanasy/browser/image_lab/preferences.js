"use strict";
(()=>{
    const byId=id=>document.getElementById(id);
    const card=byId("preferences"),font=byId("uiFont"),language=byId("uiLanguage");
    const status=byId("preferenceStatus"),root=document.documentElement;
    const themes=[...document.querySelectorAll("input[name=theme]")];
    const modes=[...document.querySelectorAll("input[name=appearanceMode]")];
    const defaults={theme:"jade",mode:"light",font:"system",language:"zh-CN"};
    let key="";
    const english=new Map(`TileFlow 图块工坊|TileFlow
图块工坊|TileFlow
图像处理|Image processing
图片库|Gallery
作业记录|Job history
测试中心|Test center
文件系统|File system
设置|Settings
切换账户|Switch account
在当前窗口切换|Switch here
另开标签页|New tab
另开窗口|New window
使用指引|User guide
退出登录|Sign out
在当前窗口切换账户|Switch account in this window
用户名|Username
密码|Password
登录并切换|Sign in and switch
上传到我的图片|Upload to my images
上传到公共图片库|Upload to shared gallery
新建文件夹|New folder
新建公共文件夹|New shared folder
清空选择|Clear selection
用于图像处理|Use images
重命名作业|Rename job
作业名称|Job name
保存名称|Save name
快速上手|Quick start
在「图像处理」从本地或图片库选图。|Select images from your device or gallery.
选择处理方式和优先级，提交作业。|Choose an operation and priority, then submit.
在「作业记录」查看进度并下载成品。|Check progress and download results in Job history.
详细说明文档|Detailed guide
知道了|Got it
登录|Sign in
忘记密码|Forgot password
当前密码|Current password
一次性恢复码|Recovery code
新密码|New password
确认新密码|Confirm new password
输入用户名确认注销|Enter your username to confirm deletion
确认|Confirm
首次设置|Initial setup
注册账号|Create an account
权限|Role
普通用户|User
管理员|Administrator
管理员邀请码|Admin invitation code
注册|Register
批准扩容|Approve expansion
暂不扩容|Skip expansion
作业数|Jobs
运行中|Running
已完成|Completed
资源监视器|Resource monitor
个人账号|Account
服务器资源|Server resources
急件额度|Urgent quota
全局急件准入比例|Urgent job share
刷新用量|Refresh usage
急件目标占比|Target share
自动（25% 至 75%）|Automatic (25% to 75%)
其他比例|Custom share
百分比|Percentage
保存比例|Save share
每账号同时在途的急件|Concurrent urgent jobs per account
默认上限|Default limit
保存默认值|Save default
账号|Account
单独上限|Account limit
保存|Save
恢复默认|Reset
0 表示暂停接收新急件。降低额度不影响已提交作业。|Zero pauses new urgent jobs. Lower limits do not affect submitted jobs.
提额申请|Quota requests
刷新|Refresh
显示名称|Display name
系统设置|System settings
系统设置说明|About system settings
图片库说明|About the gallery
独立备份区说明|About backups
挂载其他磁盘说明|About mounting disks
样本集按测试顺序排列。Kodak24 与 Natural120 的前 24 张共用原图。自定义图片可放入新建文件夹。|Datasets follow test order. Kodak24 shares the first 24 images of Natural120. Create folders for your own images.
备份保存在主镜像外，包含主盘文件和作业数据。自动备份开启后，系统在空闲时按日备份有变化的主盘，保留最近 3 份自动版本。|Backups contain files and job data outside the main image. When enabled, automatic backups run daily when idle if the disk changed. The last three automatic versions are kept.
将 TileFlow 镜像放入实例的 volumes/磁盘名/disk.img，刷新后选择。校验通过后只读浏览，不改动主盘。|Place the image at volumes/disk-name/disk.img and refresh. Verified images open read-only.
暂无备份|No backups
配色方案|Color scheme
显示模式|Display mode
浅色|Light
深色|Dark
松绿|Jade
海蓝|Ocean
鸢紫|Iris
陶橙|Clay
石墨|Slate
界面语言|Language
界面字体|Font
系统默认|System default
无衬线体|Sans serif
衬线体|Serif
等宽字体|Monospace
更改即时生效，按账号保存在此浏览器。|Changes apply immediately and are saved for this account in this browser.
已保存到此浏览器。|Saved in this browser.
已恢复默认设置。|Defaults restored.
已应用，浏览器未允许保存。|Applied. Browser storage is unavailable.
账号安全|Account security
登录密码|Password
修改密码|Change password
生成恢复码|Generate code
邀请管理员|Invite admin
生成邀请码|Create invitation
永久移除账号|Permanently remove account
注销账号|Delete account
优化目标|Optimization goal
节省资源|Efficiency
平衡|Balanced
性能优先|Performance
全部恢复自动|Reset to automatic
策略脚本|Policy script
填入示例|Load example
可用条件与限制|Conditions and limits
导入 JSON（最多 8 KiB）|Import JSON (up to 8 KiB)
当前生效|Active settings
撤销修改|Discard changes
保存设置|Save settings
虚拟磁盘|Virtual disk
独立备份区|Backup storage
立即备份|Back up now
开启自动备份|Enable automatic backups
关闭自动备份|Disable automatic backups
自动备份已关闭|Automatic backups are off
空闲时按日检查变化 · 自动版本保留最近 3 份|Daily when idle and changed · Keep three automatic backups
挂载其他磁盘|Mount another disk
校验并挂载|Verify and mount
卸载|Unmount
目录与数据块|Directories and blocks
操作账户|Account
视图|View
镜像目录|Disk hierarchy
按用户分组|By user
当前文件系统处于只读模式。|The file system is read-only.
上一页|Previous
下一页|Next
用户分布|Users
作业占用|Job storage
作业列表与详情|Jobs and details
作业详情|Job details
新建作业|New job
本地上传|Local upload
图片|Image
支持 PNG 和 JPEG 格式|PNG and JPEG supported
处理方式|Operation
灰度化|Grayscale
反色|Invert
高斯模糊（5×5）|Gaussian blur (5×5)
Sobel 边缘检测|Sobel edges
中值去噪（3×3）|Median filter (3×3)
优先级|Priority
普通|Normal
急件|Urgent
提交作业|Submit job
申请提额|Request increase
正在读取额度…|Loading quota…
申请提高急件额度|Request a higher quota
希望同时处理的急件总数|Requested concurrent urgent jobs
申请原因（选填）|Reason (optional)
提交申请|Submit request
调度策略|Scheduling policy
队列来源|Queue source
当前测试|Current test
全局作业|Global jobs
筛选作业|Filter jobs
当前作业|Current jobs
暂无作业|No jobs
从作业记录添加|Add from history
选择图片，开始处理|Select images to begin
可批量上传 PNG 或 JPEG，提交后在这里查看进度。|Upload one or more PNG or JPEG images to track progress here.
提交作业后，进度和结果会显示在这里。|Progress and results will appear here after submission.
分块详情|Tile details
管理此作业|Manage job
暂停作业|Pause job
重命名|Rename
下载 PNG|Download PNG
作业回放|Job replay
播放|Play
回到结果|Back to result
图块画布|Tile canvas
等格查看窄边|Equal tile sizes
定位图块|Locate tile
故障恢复|Recovery
缩略图|Thumbnails
作业缩略图|Job thumbnails
关闭缩略图|Close thumbnails
恢复跟随|Resume tracking
筛选用户|Filter users
全部用户|All users
进程时间线|Process timeline
显示|Show
同轮作业|Same trial
时间范围|Time range
全程|All time
最近 30 秒|Last 30 seconds
选中图块|Selected tile
普通计算|Normal compute
高优计算|Urgent compute
持久化|Persist
异常退出|Unexpected exit
重派|Retry
高优入队|Urgent queued
单块执行历史|Tile history
作业资源回放|Resource replay
此作业没有资源采样|No resource samples for this job
作业与进程|Jobs and processes
系统核心服务|Core services
作业调度服务|Job scheduler
用户作业|User jobs
文件系统与 I/O|File system and I/O
内存管理|Memory management
备份与恢复|Backup and restore
后台维护任务|Background maintenance
未关联计算进程|Unassigned workers
共享|Shared
共享原图服务|Shared image service
缓存预算调整|Cache budget
备份巡检|Backup timer
提交恢复|Submission recovery
在线校准|Online calibration
镜像备份|Disk backup
镜像恢复|Disk restore
完整性校验|Integrity check
备份写入|Backup writer
挂载校验|Mount check
磁盘维护|Disk maintenance
名称|Name
内存|Memory
资源保护|Resource protection
内存与存储|Memory and storage
服务内存|Service memory
Linux 交换区|Linux swap
虚拟地址空间|Virtual address space
共享内存池|Shared memory pool
块缓存|Block cache
持久化磁盘|Persistent disk
应用|Apply
服务恢复记录|Recovery log
时间详情|Time details
我的图片|My images
公共图片库|Shared gallery
根目录|Root
添加文件|Add file
添加图片|Add image
添加公共图片|Add shared image
新建目录|New folder
新建图片文件夹|New image folder
新建公共图片文件夹|New shared image folder
预览|Preview
移出当前作业|Remove from current jobs
加入当前作业|Add to current jobs
恢复作业|Resume job
删除作业|Delete job
取消作业|Cancel job
停止作业|Stop job
完成|Done
就绪|Ready
已暂停|Paused
已取消|Canceled
暂无作业记录|No job history
提交图片后可在这里查看和管理。|Submitted jobs will appear here.
查看|View
校验|Verify
回滚|Restore
删除|Delete
预设测试|Presets
自定义测试|Custom test
测试记录|Test history
历史回放|Replay
标准测试|Standard tests
测试资源|Test resources
每轮图片|Images per trial
工作负载|Workload
算子|Operation
查看历史案例 ↗|View previous cases ↗
导出计划|Export plan
修改并进入自定义测试|Customize
本地离线回放|Offline replay
新窗口回放 ↗|Replay in new window ↗
启动测试并回放 ↗|Run and replay ↗
开始测试|Start test
样本集|Dataset
选图|Selection
服务 CPU|Service CPU
忙碌执行端|Busy workers
采样进程|Sampled processes
最近更新|Updated
已结束作业|Finished jobs
关闭|Close
关闭图片库|Close gallery
工作区导航|Workspace
搜索文件名|Search filenames
图片分类|Image category
账户菜单|Account menu
设置类别|Settings tabs
上传到此文件夹|Upload here
删除空文件夹|Delete empty folder
我的文件|My files
恢复默认设置|Reset settings
显示名称已保存|Display name saved
服务器 CPU|Server CPU
服务器内存|Server memory
固定派发上限|Fixed dispatch limit
就绪图块|Ready tiles
内存软预算|Soft memory budget
服务器资源设置|Server settings
可用内存|Available memory
自动|Automatic
手动|Manual
添加|Add
上传|Upload
公共上传|Shared uploads
全部图片|All images
放大样例|Enlargement samples
边界样例|Boundary samples
暂无图片|No images
没有匹配的图片|No matching images
正在读取图片库…|Loading gallery…
暂停接收急件|Urgent submissions paused
额度暂不可用|Quota unavailable
已占用急件额度|Urgent jobs in use
没有匹配的作业|No matching jobs
公共图片|Public images
个人文件|Personal files
系统及其他|System and other
空闲|Free
镜像版本|Disk format
检查点|Checkpoint
已用 inode|Inodes used
已分配数据块|Allocated blocks
用户数|Users
数据块大小|Block size
主盘|Main disk
目录|Folder
文件|File
逻辑分组|Logical group
系统区|System
作业目录|Job folders
空闲块|Free blocks
公共与个人图片|Shared and private images
可用于新作业|Available for new jobs
包含校验摘要|Includes checksums
原图、像素、图块和成品|Originals, pixels, tiles and output
超级块、位图、inode 表与检查点|Superblock, bitmap, inodes and checkpoints
每块 4 KiB · 选择下方节点查看目录或文件|4 KiB per block · Select a node to inspect it
暂时没有备份。备份保存到镜像外的独立目录，包含主盘文件和作业数据。|No backups yet. Backups include files and job data and are stored outside the disk image.
未发现可挂载镜像|No disk images available
搜索作业|Search jobs
文件名|Filename
内容大小|Size
占用块数|Blocks
首块|First block
上传文件|Upload
解码原图|Decoded image
正式图块|Committed tiles
PNG 成品|PNG output
暂存|Staging
作业信息|Job information
执行中|Running
已停止|Stopped
已暂停，进度已保留|Paused. Progress saved.
未完成|Incomplete
当前账户|Current account
未命名作业|Untitled job
申请|Request
强制重启|Force restart
包括已结束和已暂停的作业|Includes completed and paused jobs
新提交的作业会自动加入。移出只影响自己的列表，作业记录、文件和运行状态都会保留。|New jobs appear automatically. Removing a job here keeps its history, files and running state.
我的图片库|My gallery
选择切换方式|Select switch method
普通作业|Regular jobs
性能|Performance
自动备份|Automatic backup
手动备份|Manual backup
回滚前保护|Pre-restore backup
上传文件夹|Upload folder
下载|Download
删除文件|Delete file
删除图片|Delete image
删除公共图片|Delete shared image
删除空目录|Delete empty folder
正在处理…|Working…
文件系统设置|File system settings
筛选|Filter
清空|Clear
关闭窗口|Close window
选择图片|Select images
已保存|Saved
取消|Cancel
作业|Jobs
当前|Current
筛选条件|Filter
高级选项|Advanced
自动调整|Automatic
本轮作业|Trial jobs
自测作业|Test jobs
选择一份测试作业查看执行过程。|Select a test job to see its progress.
仅显示本次自测|Current test only
当前作业说明|About current jobs
作业记录说明|About job history
选择图片，开始处理说明|About image selection
新建作业说明|About new jobs
空闲时按日检查变化|Daily when idle`.split("\n").map(line=>line.split("|")));
    // Match complete labels only. The captured values come from live counters.
    const dynamic=[
        [/^线程 (\d+)$/,"Threads $1"],
        [/^还可提交 (\d+) 张 · 已用 (.+)$/,"$1 remaining · $2 used"],
        [/^额度已用完 · 已用 (.+)$/,"Quota reached · $1 used"],
        [/^实时同步 · (.+)$/,"Live · $1"],
        [/^剩余 (.+)，总容量 (.+)$/,"$1 free of $2"],
        [/^建议扩至 (.+)$/,"Expand to $1"],
        [/^(\d+) 个版本 · 占用 (.+) · 所在卷可用 (.+)$/,"$1 versions · $2 used · $3 available"],
        [/^共 (\d+) 份作业 · 按占用空间降序$/,"$1 jobs · Largest first"],
        [/^(\d+) 份作业$/,"$1 jobs"],[/^(\d+) 项$/,"$1 items"],
        [/^(\d+) 块$/,"$1 blocks"],[/^(\d+) 张$/,"$1 images"],
        [/^已选 (\d+) 张$/,"$1 selected"],[/^(\d+) 张 · 占用 (.+)$/,"$1 images · $2 used"],
        [/^(\d+) 个子目录 · (\d+) 个文件$/,"$1 folders · $2 files"],
        [/^主盘 #(\d+)$/,"Disk #$1"],[/^目录 #(\d+)$/,"Folder #$1"],[/^文件 #(\d+)$/,"File #$1"],
        [/^操作账号 (.+)$/,"Account $1"],[/^(.+) · 作业 ([\d.]+ [A-Za-z]+)$/,"$1 · Jobs $2"],
    ];
    function lookup(text){
        if(english.has(text))return english.get(text);
        if(!/[\u3400-\u9fff]/.test(text))return;
        for(const [pattern,replacement] of dynamic)if(pattern.test(text))return text.replace(pattern,replacement);
        const label=text.match(/^(.+?) (\([\d/]+\)|[\d.]+ [A-Za-z]+)$/);
        if(label&&english.has(label[1]))return english.get(label[1])+" "+label[2];
    }
    const original=new WeakMap();
    // Keep account data, filenames, test inputs and machine-readable strings intact.
    const skip="script,style,code,pre,textarea,[translate=no],#accountName,#identityName,#title,.job-name,#selectedLibrary,#fileOwner,#galleryFiles,#photoGrid strong,#storageJobs strong,#storageOwners,#folderTree span,#inodeMap strong,#filePath,#mountTree,#inviteCode,#actionResult,#quotaOverride select,#queueFilter";
    const attrs=["aria-label","placeholder"];
    function translate(node,attribute=""){
        const value=attribute?node.getAttribute(attribute):node.data;
        if(!value)return;
        if(!attribute&&node.parentElement?.matches("option:not([value])"))return;
        const entries=original.get(node)||{};
        const last=entries[attribute];
        const source=last&&last.output===value?last.source:value;
        const text=source.trim();
        const translated=lookup(text);
        const output=root.lang==="en"&&translated?source.replace(text,translated):source;
        if(output===value)return;
        entries[attribute]={source,output};
        original.set(node,entries);
        if(attribute)node.setAttribute(attribute,output);
        else node.data=output;
    }
    function update(node){
        if(node.nodeType===Node.TEXT_NODE){
            if(node.parentElement&&!node.parentElement.closest(skip))translate(node);
            return;
        }
        if(node.nodeType!==Node.ELEMENT_NODE||node.closest(skip))return;
        for(const attr of attrs)if(node.hasAttribute(attr))translate(node,attr);
        for(const child of node.childNodes)update(child);
    }
    const observer=new MutationObserver(records=>{
        for(const entry of records){
            if(entry.type==="childList"){
                for(const node of entry.addedNodes)if(node.isConnected)update(node);
            }else if(entry.target.isConnected)update(entry.target);
        }
    });
    function apply(prefs){
        const lang=prefs.language==="en"?"en":defaults.language;
        if(card){
            const theme=themes.find(input=>input.value===prefs.theme)||themes[0];
            theme.checked=true;
            root.dataset.theme=theme.value;
            const mode=modes.find(input=>input.value===prefs.mode)||modes[0];
            mode.checked=true;
            root.dataset.mode=mode.value;
            font.value=[...font.options].some(o=>o.value===prefs.font)?prefs.font:defaults.font;
            root.dataset.font=font.value;
            language.value=lang;
        }else{
            root.dataset.theme=prefs.theme||defaults.theme;
            root.dataset.mode=prefs.mode||defaults.mode;
            root.dataset.font=prefs.font||defaults.font;
        }
        if(root.lang!==lang){
            observer.disconnect();
            root.lang=lang;
            update(document.body);
            if(root.lang==="en")observer.observe(document.body,{childList:true,subtree:true,characterData:true,
                attributes:true,attributeFilter:attrs});
        }
    }
    window.applyPreferences=name=>{
        key="tileflow.appearance.v1."+encodeURIComponent(name);
        let prefs;
        try{prefs=JSON.parse(localStorage.getItem(key));}catch{}
        apply(prefs||defaults);
    };
    function save(reset=false){
        const prefs=reset?defaults:{theme:themes.find(t=>t.checked).value,mode:modes.find(t=>t.checked).value,font:font.value,language:language.value};
        apply(prefs);
        try{
            if(reset)localStorage.removeItem(key);
            else localStorage.setItem(key,JSON.stringify(prefs));
            status.hidden=true;
            status.textContent="";
        }catch{
            status.textContent="已应用，浏览器未允许保存。";
            status.hidden=false;
        }
    }
    if(!card)return;
    card.addEventListener("change",()=>save());
    byId("resetAppearance").onclick=()=>save(true);
})();

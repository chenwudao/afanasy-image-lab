// Real Chromium contexts with independent cookie jars. Two contexts, three accounts.
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");
const path=require("node:path");
const [base,root]=process.argv.slice(2);
const password=process.env.IMAGE_TEST_PASSWORD;

async function run(){
    const browser=await chromium.launch({executablePath:process.env.CHROME_PATH||"/usr/bin/google-chrome",headless:true});
    const errors=[];
    try {
        const ordinary=await browser.newContext({acceptDownloads:true,locale:"zh-CN"});
        const operator=await browser.newContext({acceptDownloads:true,locale:"zh-CN"});
        const a=await ordinary.newPage(), b=await operator.newPage();
        for(const page of [a,b])page.on("pageerror",err=>errors.push(err.message));
        async function login(page,user){
            await page.goto(base);
            await page.locator("#login").getByLabel("用户名").fill(user);
            await page.locator("#login").getByLabel("密码").fill(password);
            await page.getByRole("button",{name:"登录",exact:true}).click();
            await page.getByRole("heading",{name:"当前作业"}).waitFor();
        }
        async function submit(page,file){
            await page.getByLabel("图片",{exact:true}).setInputFiles(path.join(root,file));
            const ack=page.waitForResponse(r=>r.url().endsWith("/api/jobs")&&r.request().method()==="POST");
            await page.getByRole("button",{name:"提交作业",exact:true}).click();
            const response=await ack;assert.equal(response.status(),201);
            return (await response.json()).key;
        }
        await login(a,"alice");await login(b,"bob");
        await a.locator("#settingsNav").click();
        await a.locator("#accountName").filter({hasText:"alice"}).waitFor();
        assert(await a.locator("#serverOptions").isHidden());
        assert(await a.locator("#systemPane").isHidden());
        await a.locator("#workbenchNav").click();
        assert.equal((await ordinary.request.get(base+"/api/presets")).status(),403);
        assert.equal((await ordinary.request.get(base+"/api/replays/joint")).status(),403);
        assert.equal((await ordinary.request.get(base+"/api/workers")).status(),403);
        assert.equal((await ordinary.request.post(base+"/api/jobs/demo",{headers:{"X-Image-Lab":"1"},data:{}})).status(),403);
        assert(await a.locator("#reportNav").isHidden());
        assert(await a.locator("#presetPanel").isHidden());
        assert(await a.locator("#manualDemo").isHidden());
        await b.locator('select[name="operation"]').selectOption("median");
        const foreign=await submit(b,"source.jpg");
        const submitted=await operator.request.get(base+"/api/jobs/"+foreign);
        assert.equal((await submitted.json()).operation,"median");
        for(const suffix of ["","/events","/tiles/0","/download"]){
            assert.equal((await ordinary.request.get(base+"/api/jobs/"+foreign+suffix)).status(),404);
        }
        assert(!(await (await ordinary.request.get(base+"/api/jobs")).json()).some(j=>j.key===foreign));
        assert.equal((await ordinary.request.get(base+"/api/queue")).status(),403);
        assert.equal(await a.locator("#jobs button").filter({hasText:"source.jpg"}).count(),0);
        assert.equal((await ordinary.request.post(base+"/api/jobs/"+foreign+"/terminate",
            {headers:{"X-Image-Lab":"1"},data:{tile:0,attempt:1,pid:1}})).status(),403);
        await b.getByRole("button",{name:"退出登录"}).click();
        await b.getByRole("button",{name:"登录",exact:true}).waitFor();
        assert.equal((await operator.request.get(base+"/api/jobs")).status(),401);
        await login(b,"manager");
        await b.locator("#settingsNav").click();
        await b.locator("#serverOptions").click();
        await b.locator("#opt-workers").waitFor();
        assert.equal(await b.locator("#resourceForm input[type=checkbox]").count(),0);
        await b.locator("#opt-workers").selectOption("2");
        assert(await b.locator("#settingsGoal").isDisabled());
        await b.locator("#automaticAll").click();
        assert(await b.locator("#settingsGoal").isEnabled());
        await b.locator("#workbenchNav").click();
        const key=await submit(a,"source.png");
        await b.locator("#title").filter({hasText:"source.png"}).waitFor({timeout:30000});
        await b.locator("#runLabels button").filter({hasText:"alice"}).first().waitFor({timeout:60000});
        const stop=b.locator('#workerCards [data-job-key="'+key+'"]').getByRole("button",{name:/^终止 PID /}).first();
        await stop.waitFor({timeout:60000});
        const old=Number((await stop.textContent()).split(" ").pop());
        const card=b.locator('.worker-card[data-pid="'+old+'"]');
        const tile=Number(await card.getAttribute("data-tile"));
        const worker=await card.getAttribute("data-worker");
        const outline=b.getByRole("button",{name:"图块 "+tile,exact:true});
        await outline.waitFor();
        assert.equal(await outline.getAttribute("data-worker"),worker);
        assert.match(await outline.getAttribute("class"),/worker-outline/);
        // Target this specific PID even if the next refresh reorders rows.
        await b.getByRole("button",{name:"终止 PID "+old,exact:true}).click();
        await b.getByRole("button",{name:"图块 "+tile,exact:true}).click();
        const history=b.locator("#history");
        await history.getByText(/重新入队/).waitFor({timeout:60000});
        const attempt=(n,state)=>history.locator('li[data-state="'+state+'"]').filter({hasText:"第 "+n+" 次"});
        await attempt(2,"started").waitFor({timeout:60000});
        const next=Number((await attempt(2,"started").locator("code").textContent()).match(/PID (\d+)/)[1]);
        assert.notEqual(old,next);
        assert.equal(await attempt(1,"started").locator("code").textContent(),"PID "+old);
        await attempt(2,"committed").waitFor({timeout:90000});
        const recovery=b.locator("#recoveryPanel");
        await recovery.getByText(/已接手，完成提交/).waitFor();
        assert.match(await recovery.textContent(),new RegExp("PID "+old));
        assert.match(await recovery.textContent(),new RegExp("PID "+next));
        await b.route("**/api/workers",route=>route.fulfill({status:503,body:""}));
        await b.locator("#workerSync").filter({hasText:"监控暂时离线"}).waitFor();
        assert.equal(await b.locator("#workerCards .worker-stop").count(),0);
        await b.unroute("**/api/workers");
        await b.locator("#workerSync").filter({hasText:"实时监控"}).waitFor();
        await b.reload();
        await b.locator("#archiveNav").click();
        await b.locator("#jobs button").filter({hasText:"source.png"}).first().click();
        await b.getByRole("button",{name:"图块 "+tile,exact:true}).click();
        await recovery.getByText(/已接手，完成提交/).waitFor();
        await b.getByRole("button",{name:"投影视图"}).click();
        assert(await b.locator("aside").isHidden());
        assert.equal(await b.locator("body").getAttribute("data-view"),"projection");
        assert(await b.locator("#canvas").isVisible());
        assert(await b.locator("#workerCards").isVisible());
        await b.screenshot({path:path.join(root,"projection.png")});
        await b.getByRole("button",{name:"退出投影"}).click();
        assert.match(await recovery.textContent(),/重新派发/);
        await b.screenshot({path:path.join(root,"admin-recovery.png"),fullPage:true});
        await a.getByRole("link",{name:"下载 PNG"}).waitFor({timeout:90000});
        await a.waitForFunction(()=>Array.from(document.querySelectorAll("#canvas img")).length===9&&
            Array.from(document.querySelectorAll("#canvas img")).every(img=>img.complete&&img.naturalWidth>0));
        const last=a.getByRole("button",{name:"图块 8",exact:true}).locator("img");
        assert.deepEqual(await last.evaluate(img=>[img.naturalWidth,img.naturalHeight]),[2,22]);
        await a.screenshot({path:path.join(root,"user-completed.png"),fullPage:true});
        const pending=a.waitForEvent("download");await a.getByRole("link",{name:"下载 PNG"}).click();
        const download=await pending;
        const actual=await fs.readFile(await download.path()), reference=await fs.readFile(path.join(root,"png-gray.png"));
        // PNG compression is configurable. Avoid a massive byte-by-byte assertion diff.
        if (!actual.equals(reference)) {
            const identical=await a.evaluate(async encoded=>{
                const images=await Promise.all(encoded.map(s=>createImageBitmap(
                    new Blob([Uint8Array.from(atob(s),c=>c.charCodeAt(0))],{type:"image/png"}))));
                const [left,right]=images;
                if(left.width!==right.width || left.height!==right.height) return false;
                const pixels=images.map(image=>{
                    const ctx=new OffscreenCanvas(image.width,image.height).getContext("2d");
                    ctx.drawImage(image,0,0);
                    return ctx.getImageData(0,0,image.width,image.height).data;
                });
                return pixels[0].every((v,i)=>v===pixels[1][i]);
            },[actual,reference].map(buffer=>buffer.toString("base64")));
            assert(identical,"download differs from reference pixels");
        }
        assert(!await a.getByRole("button",{name:/终止 PID/}).count());
        await b.locator("#workbenchNav").click();
        await b.locator("#goLabs").click();
        assert.equal(await b.locator("body").getAttribute("data-view"),"report");
        await b.locator("#player").waitFor();
        assert.equal(await b.locator("#dimension option").count(),7);
        assert.equal(await b.locator("#studyGroup option").count(),9);
        assert.equal(await b.locator("#caseList button").count(),5);
        await b.locator("#toggleArchive").click();
        await b.locator("#multi").check();
        await b.locator('[data-id="photo-joint"],[data-id="joint"]').first().click();
        await b.locator("#caseTitle").filter({hasText:"急件插队与进程故障"}).waitFor();
        await b.locator("#next").click();
        assert.match(await b.locator("#frameNo").textContent(),/第 2 /);
        await b.screenshot({path:path.join(root,"replay.png")});
        await b.locator("#runLab").click();
        const imagePreset=b.getByRole("button",{name:"运行图片分块与像素校验"});
        await imagePreset.waitFor();
        assert.equal(await b.locator("#presetCards button").count(),10);
        await imagePreset.click();
        await b.locator('body[data-view="trace"]').waitFor({timeout:60000});
        await b.waitForFunction(()=>{
            const job=document.querySelector("#jobs [aria-current=true]");
            const card=document.querySelector("#workerCards [aria-current=true]");
            const tile=document.querySelector("#canvas .selected");
            return job&&card&&tile&&job.dataset.jobKey===card.dataset.jobKey&&Number(card.dataset.tile)>0&&
                tile.getAttribute("aria-label")==="图块 "+card.dataset.tile;
        },{},{timeout:60000});
        await b.locator("#jobTestResult").click();
        await b.locator("#presetResult").waitFor();
        await b.locator('#presetStatus[data-status="passed"]').waitFor({timeout:150000});
        const evidence=b.locator("#presetEvidence tbody tr");
        assert.equal(await evidence.count(),4);
        assert.match(await evidence.first().textContent(),/384×256.*6 列 × 4 行/);
        assert((await b.locator("#reportExpected").textContent()).length>0);
        await b.screenshot({path:path.join(root,"acceptance-report.png")});
        await evidence.filter({hasText:"花窗"}).getByRole("button",{name:"查看作业"}).click();
        await b.locator("#tileDimensions").filter({hasText:"图块 1，1 × 63 像素"}).waitFor();
        await b.getByLabel("等格查看窄边").check();
        assert.equal(await b.locator("#canvas .tile").count(),2);
        assert.equal(await b.locator("body").getAttribute("data-view"),"trace");
        await b.locator(".timeline-bar").first().waitFor({timeout:30000});
        assert.equal(await b.locator("#jobs button").filter({hasText:/验收：图片校验/}).count(),4);
        assert.equal(await b.locator("#workerCards .worker-stop").count(),0);
        assert.equal(await b.locator("#presetCards").getByText("课程要求 · B",{exact:true}).count(),0);
        await b.getByRole("button",{name:"投影视图",exact:true}).click();
        await b.keyboard.press("Escape");
        assert.equal(await b.locator("body").getAttribute("data-view"),"trace");
        await b.getByRole("button",{name:"本轮测试结果",exact:true}).click();
        const artifact=await b.getByRole("link",{name:"下载验证成品 PNG"}).getAttribute("href");
        assert.equal((await operator.request.get(base+artifact)).status(),200);
        await b.setViewportSize({width:390,height:844});
        assert(await b.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        await b.getByRole("button",{name:"返回工作台"}).click();
        assert.equal(await b.locator("#jobs button").filter({hasText:"验收"}).count(),0);
        assert(await b.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        assert(await b.locator("aside").isHidden());
        await b.getByRole("button",{name:"作业列表与提交"}).click();
        assert(await b.locator("#upload").isVisible());
        await b.setViewportSize({width:1440,height:960});
        assert(await b.locator("#manualDemo").isHidden());
        await b.locator("#goLabs").click();
        await b.locator("#runLab").click();
        await b.getByRole("button",{name:"启动样图演示"}).click();
        await b.locator("#title").filter({hasText:"鹦鹉"}).waitFor();
        await b.waitForFunction(()=>document.querySelector("#canvas img") &&
            document.querySelector("#workerCards .worker-stop:not(:disabled)"),{},{timeout:90000});
        await b.evaluate(()=>window.scrollTo(0,0));
        await b.screenshot({path:path.join(root,"workbench-demo.png")});
        await b.getByRole("button",{name:"投影视图",exact:true}).click();
        await b.screenshot({path:path.join(root,"projection-demo.png")});
        await b.getByRole("button",{name:"退出投影",exact:true}).click();
        assert.deepEqual(errors,[]);
        console.log("PASS two browser sessions, owner isolation, admin kill: tile",tile,"PID",old,"->",next,
                    "attempt 2 committed; 9 real previews, correct PNG download, preset pixel check; job",key);
    }finally{await browser.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

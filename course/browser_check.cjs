// Real Chromium contexts with independent cookie jars. Two contexts, three accounts.
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");
const path=require("node:path");
const [base,root]=process.argv.slice(2);
const password=process.env.IMAGE_TEST_PASSWORD;

async function checkPhotoReplays(page){
    const result=await page.evaluate(async()=>{
        const ids=["paging","blocks","snapshot","restart","verify","memory","services","pool"];
        for(const id of ids){
            const panel=Verification.fixed([{id,title:id}],[]);
            const photos=[...panel.querySelectorAll("img")];
            if(!photos.length)throw Error("No preview for "+id);
            await Promise.all(photos.map(img=>img.decode()));
        }
        const check={id:"images",title:"分块"};
        const frame=(ms,state)=>({id:check.id,state:"tiles",ms,updates:[{
            key:"demo",name:"花窗",width:65,height:63,side:64,events:[{tile:0,state}]
        }]});
        const events=[frame(10,"started"),frame(20,"committed")];
        const render=ms=>Verification.fixed([check],events,ms);
        const end=render(20);
        await end.querySelector(".spec-frame img").decode();
        return [end.querySelectorAll(".spec-frame [data-phase=done]").length,
            render(10).querySelectorAll(".spec-frame [data-phase=busy]").length,
            render(0).querySelectorAll(".spec-frame").length,
            Verification.fixed([{id:"contention"}],[]).querySelectorAll("img").length];
    });
    assert.deepEqual(result,[1,1,0,0]);
}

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
        assert.equal((await ordinary.request.get(base+"/api/testing/catalog")).status(),403);
        assert.equal((await ordinary.request.get(base+"/api/replays/joint")).status(),403);
        assert.equal((await ordinary.request.get(base+"/api/workers")).status(),403);
        assert.equal((await ordinary.request.post(base+"/api/jobs/demo",{headers:{"X-Image-Lab":"1"},data:{}})).status(),403);
        assert(await a.locator("#reportNav").isHidden());
        assert(await a.locator("#presetPanel").isHidden());
        assert.equal(await a.locator("#manualDemo").count(),0);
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
        await b.locator("#identity").click();
        await b.getByRole("button",{name:"退出登录"}).click();
        await b.getByRole("button",{name:"登录",exact:true}).waitFor();
        assert.equal((await operator.request.get(base+"/api/jobs")).status(),401);
        await login(b,"manager");
        await checkPhotoReplays(b);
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
        await b.locator('#runLabels button[aria-label*="alice"]').first().waitFor({timeout:60000});
        const group=b.locator('#dispatchList [data-id="'+key+'"]');
        await b.locator('#dispatchList > [data-id="jobs"] > summary').click({timeout:60000});
        await group.locator(":scope > summary").click();
        const assigned=group.locator("[data-assigned]").first();
        await assigned.waitFor({timeout:60000});
        const old=Number(await assigned.getAttribute("data-pid"));
        assert.equal(await group.locator('[data-pid="'+old+'"]').count(),1);
        const card=b.locator('.timeline-bar[data-pid="'+old+'"]').last();
        const tile=Number(await card.getAttribute("data-tile"));
        const worker=await card.getAttribute("data-worker");
        const outline=b.getByRole("button",{name:"图块 "+tile,exact:true});
        await outline.waitFor();
        assert.equal(await outline.getAttribute("data-worker"),worker);
        assert.match(await outline.getAttribute("class"),/worker-outline/);
        // Target this specific PID even if the next refresh reorders rows.
        b.once("dialog",dialog=>dialog.accept());
        await group.locator('[data-pid="'+old+'"]').click();
        await b.locator("#processMenu").getByRole("button",{name:"终止本次计算",exact:true}).click();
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
        assert.equal(await b.locator(".worker-panel,#workerCards,#workerSync").count(),0);
        await b.reload();
        await b.locator("#archiveNav").click();
        await b.locator("#jobs button").filter({hasText:"source.png"}).first().click();
        await b.getByRole("button",{name:"图块 "+tile,exact:true}).click();
        await recovery.getByText(/已接手，完成提交/).waitFor();
        assert(await b.locator("#canvas").isVisible());
        assert(await b.locator("#timeline").isVisible());
        assert(await b.locator("#workbenchHead #eventPlayback").isVisible());
        assert((await b.locator("#runLabels button").allTextContents()).every(w=>/^W\d+$/.test(w)));
        await b.click("#openThumbs");
        const thumb=b.locator('.job-thumb[data-key="'+key+'"]');
        await thumb.locator('.thumb-lane button[data-tile="'+tile+'"]').first().click();
        await b.locator('#canvas .tile.selected[title^="图块 '+tile+'，"]').waitFor();
        assert(await b.locator("#jobThumbs").isHidden());
        assert.match(await recovery.textContent(),/重新派发/);
        // Every event across retries must use the same job clock, including the recovery panel.
        const clockRows=await b.locator("#history time,#recoverySteps time,#eventTime time").evaluateAll(
            nodes=>nodes.map(n=>[Date.parse(n.dateTime),n.textContent]));
        assert(clockRows.length>3);
        for(const [,text] of clockRows)assert.match(text,/^\d+\.\d{3} 秒$/);
        assert.equal(new Set(clockRows.map(([ms,text])=>ms-Math.round(parseFloat(text)*1000))).size,1);
        await history.locator("time").first().click();
        await b.locator("#timeValues").getByText("距作业开始").waitFor();
        await b.keyboard.press("Escape");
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
        await b.locator("#reportNav").click();
        assert.equal(await b.locator("body").getAttribute("data-view"),"report");
        await b.locator("#tc-custom").click();
        await b.locator('select:has(option[value="SIPI70-v1"])').first().waitFor({state:"attached"});
        assert.equal(await b.locator(".tc-message").textContent(),"");
        await b.locator("#tc-cases").click();
        assert.equal(await b.getByRole("button",{name:"修改并进入自定义测试"}).count(),0);
        const offline=b.getByRole("button",{name:"本地离线回放",exact:true});
        await offline.click();
        await b.locator(".tc-frame").waitFor();
        assert.equal(await b.locator(".tc-replays > details > summary").count(),3);
        await b.evaluate(()=>window.refreshQuota());
        for(const id of ["archiveNav","settingsNav"])
            assert.equal(await b.locator("#"+id+" > svg.ui-icon").count(),1);
        const firstCategory=b.locator(".tc-replays > details[open] > details[open] > details[open]").first();
        const infoToggle=firstCategory.locator(":scope > summary .info-dot");
        const infoPanel=firstCategory.locator(":scope > .tc-test-info");
        assert.equal(await infoPanel.isVisible(),false);
        await infoToggle.click();
        assert.deepEqual(await infoPanel.locator("dt").allTextContents(),["问题","数据集建议"]);
        assert.equal(await infoPanel.isVisible(),true);
        await infoToggle.press("Enter");
        assert.equal(await infoPanel.isVisible(),false);
        assert.equal(await b.locator(".tc-replays button").filter({hasText:"开发者案例"}).count(),18);
        assert.match(await b.locator(".tc-case-source").innerText(), /开发者案例.*并行计算性能/);
        await b.getByRole("button",{name:"下一步",exact:true}).click();
        assert.equal(await b.locator(".tc-buttons output").innerText(),"2 / 12");
        assert.equal(await b.locator("#toggleArchive,#recentCases").count(),0);
        assert.equal((await b.request.get(base+"/api/replays/core-baseline")).status(),404);
        await b.screenshot({path:path.join(root,"replay.png")});
        const [viewer]=await Promise.all([b.context().waitForEvent("page"),
            b.getByRole("button",{name:"新窗口回放 ↗"}).click()]);
        await viewer.locator("#seek").waitFor();
        assert.deepEqual(await viewer.locator("#viewNav button:visible").allTextContents(),["图像处理","作业记录"]);
        await viewer.locator("#seek").press("End");
        await viewer.locator("#openThumbs").click();
        await viewer.locator("#jobThumbs .thumb-grid").first().waitFor();
        assert.equal(await viewer.locator(".job-thumb").count(),Number(await viewer.locator("#jobCount").innerText()));
        await viewer.locator("#jobThumbs #seek").press("Home");
        await viewer.locator(".thumb-grid button[data-tile='0']").first().click();
        await viewer.locator(".mast #controls").waitFor();
        assert.equal(await viewer.locator("#jobThumbs").isVisible(),false);
        await viewer.locator("#seek").press("End");
        await viewer.locator("#archiveNav").click();
        assert.equal(await viewer.locator("#completeCount").innerText(),"144");
        await viewer.locator("#openThumbs").click();
        await viewer.locator(".thumb-lane button").first().waitFor();
        await viewer.locator("#closeThumbs").click();
        await viewer.locator("#seek").press("Home");
        assert.equal(await viewer.locator("#completeCount").innerText(),"0");
        await viewer.locator("#next").click();
        assert.equal(await viewer.locator("#trial").inputValue(),"1");
        await viewer.locator("#prev").click();
        assert.equal(await viewer.locator("#trial").inputValue(),"0");
        await viewer.close();
        await b.locator("#tc-records").click();
        assert.equal(await b.locator("#presetCards,#liveLab").count(),0);
        await b.locator("#tc-templates").click();
        await b.locator(".tc-classified > details[open] > details > summary").filter({hasText:"图像处理"}).click();
        await b.getByRole("button",{name:/T02/}).first().click();
        await b.getByText("图片分块与像素校验",{exact:true}).waitFor();
        await b.getByRole("button",{name:"修改并进入自定义测试"}).click();
        const pixelCheck=b.getByRole("checkbox",{name:"图片分块与像素校验"});
        await pixelCheck.waitFor();
        assert(!(await pixelCheck.isChecked()));
        await pixelCheck.check();
        await b.setViewportSize({width:390,height:844});
        await b.locator("#workbenchNav").click();
        assert.equal(await b.locator("#jobs button").filter({hasText:"验收"}).count(),0);
        assert(await b.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        await b.getByRole("button",{name:"作业列表与提交"}).click();
        assert(await b.locator("#upload").isVisible());
        await b.setViewportSize({width:1440,height:960});
        await b.locator("#reportNav").click();
        await b.locator("#tc-templates").click();
        await b.locator(".tc-classified > details > summary").filter({hasText:"稳定性与可靠性"}).click();
        await b.locator(".tc-classified > details[open] > details > summary").filter({hasText:"故障恢复"}).click();
        await b.getByRole("button",{name:/T07/}).first().click();
        await b.locator("summary").filter({hasText:"手动演示"}).click();
        await b.getByRole("button",{name:"启动样图演示"}).click();
        await b.locator("#title").filter({hasText:"鹦鹉"}).waitFor();
        await b.waitForFunction(()=>document.querySelector("#canvas img") &&
            document.querySelector("#dispatchList [data-assigned]"),{},{timeout:90000});
        await b.evaluate(()=>window.scrollTo(0,0));
        await b.screenshot({path:path.join(root,"workbench-demo.png")});
        await b.click("#settingsNav");
        const preferenceHelp=b.locator('button[aria-controls="appearanceHelp"]');
        assert(await b.locator("#appearanceHelp").isHidden());
        await preferenceHelp.click();
        assert(await b.locator("#appearanceHelp").isVisible());
        await preferenceHelp.press("Space");
        assert.equal(await preferenceHelp.getAttribute("aria-expanded"),"false");
        await b.locator('.mode-switch [value="dark"] + span').click();
        await b.check('#preferences [value="blue"]');
        assert(await b.locator("#preferenceStatus").isHidden());
        await b.selectOption("#uiLanguage","en");
        await b.selectOption("#uiFont","serif");
        await b.reload();
        await b.click("#settingsNav");
        assert.equal(await b.textContent("#preferencesTitle"),"System settings");
        assert.equal(await b.inputValue("#uiFont"),"serif");
        assert(await b.isChecked('#preferences [value="blue"]'));
        assert.equal(await b.locator("html").getAttribute("data-mode"),"dark");
        assert(await b.isChecked('.mode-switch [value="dark"]'));
        await b.click("#resetAppearance");
        assert.equal(await b.locator("html").getAttribute("data-mode"),"light");
        assert.equal(await b.textContent("#preferencesTitle"),"系统设置");
        assert.deepEqual(errors,[]);
        console.log("PASS two browser sessions, owner isolation, admin kill: tile",tile,"PID",old,"->",next,
                    "attempt 2 committed; 9 real previews, correct PNG download, integrated verification controls; job",key);
    }finally{await browser.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

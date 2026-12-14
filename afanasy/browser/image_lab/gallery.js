"use strict";
(() => {
    const modal=el("photoAlbum"), grid=el("photoGrid"), group=el("galleryGroup");
    const query=el("galleryQuery"), picker=el("galleryFiles"), selected=new Map();
    const status=text=>el("galleryStatus").textContent=text;
    const expanded=new Set();
    let folders=[], destinationFolder=null, items=[], datasets={}, preview=false, saving=false, publicUpload=false;
    window.chooseLibrary=photos=>{
        window.gallerySelection=photos;
        const library=photos.length>0, file=uploadForm.elements.image;
        file.disabled=library;
        file.closest("label").hidden=library;
        el("sourceLocal").setAttribute("aria-pressed",String(!library));
        el("sourceLibrary").setAttribute("aria-pressed",String(library));
        el("selectedLibrary").hidden=!library;
        el("selectedLibrary").textContent=photos.length===1?photos[0].name:"已选 "+photos.length+" 张 · 重新选择";
    };
    uploadForm.addEventListener("reset",()=>window.chooseLibrary([]));
    el("sourceLocal").onclick=()=>{window.chooseLibrary([]);uploadForm.elements.image.click();};
    function count(){
        el("galleryCount").textContent="已选 "+selected.size+" 张";
        el("galleryUse").disabled=!selected.size||saving||el("submitJob").disabled;
        el("galleryClear").disabled=!selected.size;
    }
    function draw(){
        const filter=query.value.trim().toLowerCase();
        const name=group.value, total=datasets[name];
        const list=items.filter(i=>(!name || (name==="public"?!i.private:total?i.datasets?.[name]:i.group===name))
            && i.name.toLowerCase().includes(filter));
        if(total)list.sort((a,b)=>a.datasets[name]-b.datasets[name]);
        const summary=items.length+" 张 · 占用 "+(items.reduce((n,i)=>n+i.blocks,0)/256).toFixed(2)+" MiB";
        status(total?"公共图库收录 "+items.filter(i=>i.datasets?.[name]).length+" / "+total+" 张":summary);
        grid.scrollTop=0;
        function cardFor(item){
            const card=create("article"), label=create("label"), box=create("input"),img=create("img");
            box.dataset.photo=item.id;box.hidden=preview;box.type="checkbox";box.checked=selected.has(item.id);
            box.onchange=()=>{
                if(box.checked)selected.set(item.id,item);
                else selected.delete(item.id);
                for(const copy of grid.querySelectorAll('input[data-photo="'+item.id+'"]'))copy.checked=box.checked;
                count();
            };
            img.alt="";img.loading="lazy";img.decoding="async";
            img.src=accountUrl("/api/gallery/"+item.id);
            img.onload=()=>{label.title=item.name+"\n"+img.naturalWidth+" × "+img.naturalHeight;};
            label.append(img,box,create("strong",item.name));
            const membership=Object.entries(item.datasets||{}).map(([id,n])=>id+" #"+n);
            if(item.datasets?.["单图并行大图"])label.append(create("small","单张提交 · 推荐中值去噪"));
            else if(membership.length)label.append(create("small",total?name+" #"+item.datasets[name]:membership.join(" · ")));
            const links=create("div");
            const link=(text,href)=>{
                const a=create("a",text);a.href=href;a.target="_blank";a.rel="noopener";links.append(a);
            };
            link("预览",img.src);
            if(item.credit){
                link(item.credit,item.url);link("CC BY 2.0",item.license);
            }else if(!item.private)links.append(create("span",item.group));
            if(!preview&&(item.private||user.role==="admin")){
                const del=create("button","删除");del.type="button";
                del.onclick=async()=>{
                    const scope=item.private?"我的图片":"公共图片库";
                    if(saving||!confirm("从"+scope+"删除「"+item.name+"」？"+(item.private?"":"所有账户将无法再选用这张图片。")+"已提交的作业不受影响。"))return;
                    del.disabled=true;
                    try{
                        await post("gallery/"+item.id+"/remove",{});
                        selected.delete(item.id);
                        window.chooseLibrary((window.gallerySelection||[]).filter(i=>i.id!==item.id));
                        await load(group.value);
                    }catch(e){status(e.message);del.disabled=false;}
                };
                links.append(del);
            }
            card.append(label,links);
            return card;
        }
        grid.replaceChildren();
        if(!name||name==="public"||name==="我的图片"||name==="公共上传"){
            function folder(id,title,photos,album=null){
                if(!photos.length&&(filter||(!album&&!datasets[id])))return;
                const row=create("details"),heading=create("summary"), body=create("div");
                row.dataset.folder=id;row.className="album-folder";body.className="album-images";
                heading.append(create("span",title),create("small",photos.length+(datasets[id]?" / "+datasets[id]:"")+" 张"));
                row.append(heading);
                const render=()=>{
                    if(!row.open||body.parentNode)return;
                    if(album&&(album.private||user.role==="admin")){
                        const actions=create("div"), add=create("button","上传到此文件夹"), remove=create("button","删除空文件夹");
                        actions.className="album-actions";
                        add.type=remove.type="button";remove.disabled=Boolean(items.some(i=>i.folder===album.id));
                        add.onclick=()=>pick(!album.private,album.id);
                        remove.onclick=async()=>{
                            if(saving||!confirm("删除空文件夹「"+album.name+"」？"))return;
                            try{
                                await post("gallery/folders/"+album.id+"/remove"+(album.private?"":"?public=1"),{});
                                expanded.delete(id);await load(name);
                            }catch(e){status(e.reason==="folder_not_empty"?"文件夹内还有图片，请先移除。":e.message);}
                        };
                        actions.append(add,remove);row.append(actions);
                    }
                    if(!photos.length)body.append(create("small","暂无图片"));
                    else body.append(...photos.map(cardFor));
                    row.append(body);
                };
                row.open=Boolean(filter)||expanded.has(id);
                row.ontoggle=()=>{
                    if(!filter && row.isConnected){
                        if(row.open)expanded.add(id);else expanded.delete(id);
                    }
                    render();
                };
                grid.append(row);render();
            }
            const direct=list.filter(i=>!i.folder);
            folder("private","我的图片",direct.filter(i=>i.private));
            if(name!=="我的图片"&&name!=="公共上传"){
                for(const id of Object.keys(datasets)){
                    folder(id,id,direct.filter(i=>i.datasets?.[id]).sort((a,b)=>a.datasets[id]-b.datasets[id]));
                }
            }
            for(const album of folders){
                if(name==="public"&&album.private||name==="我的图片"&&!album.private||name==="公共上传"&&album.private)continue;
                folder(album.id,(album.private?"我的图片":"公共图片库")+" / "+album.name,list.filter(i=>i.folder===album.id),album);
            }
            const other=direct.filter(i=>!i.private&&!Object.keys(i.datasets||{}).length);
            for(const group of new Set(other.map(i=>i.group)))folder(group,group,other.filter(i=>i.group===group));
        }else grid.append(...list.map(cardFor));
        if(!grid.childElementCount)grid.append(create("p",filter?"没有匹配的图片":total?"公共图库中暂无该样本集的图片。":"暂无图片，可从本地上传。"));
        count();
    }
    async function load(preferred){
        const data=await api("gallery");
        items=data.items;folders=data.folders||[];
        datasets=data.datasets||{};
        const names=["我的图片","公共上传","Kodak","Flowers","放大样例","边界样例","SIPI","其他公共图片"];
        group.replaceChildren(new Option("全部图片 ("+items.length+")",""));
        group.add(new Option("公共图片库 ("+items.filter(i=>!i.private).length+")","public"));
        for(const [id,total] of Object.entries(datasets)){
            const count=items.filter(i=>i.datasets?.[id]).length;
            group.add(new Option(id+" ("+count+"/"+total+")",id));
        }
        for(const name of names){
            const n=items.filter(i=>i.group===name).length;
            if(n||name==="我的图片")group.add(new Option(name+" ("+n+")",name));
        }
        group.value=names.includes(preferred)&&!items.some(i=>i.group===preferred)&&preferred!=="我的图片"?"public":preferred||"";
        for(const id of selected.keys())if(!items.some(i=>i.id===id))selected.delete(id);
        draw();
    }
    async function open(dataset=""){
        if(saving)return;
        preview=Boolean(dataset);
        uiHeading(el("albumTitle"),preview?"样本集预览":"图片库",preview?dataset:null);
        group.hidden=modal.querySelector("footer").hidden=el("galleryAdd").hidden=preview;
        el("albumCreate").hidden=preview;
        el("publicAlbumCreate").hidden=el("galleryPublicAdd").hidden=preview||user.role!=="admin";
        selected.clear();
        for(const item of window.gallerySelection||[])selected.set(item.id,item);
        query.value="";grid.replaceChildren();count();modal.showModal();status("正在读取图片库…");
        try{await load(dataset);}catch(e){status(e.message);}
    }
    window.openDatasetGallery=open;
    for(const id of ["galleryNav","sourceLibrary","selectedLibrary","emptyGallery"])el(id).onclick=()=>open();
    el("galleryClear").onclick=()=>{selected.clear();draw();};
    query.oninput=group.onchange=draw;
    async function createAlbum(shared){
        if(saving)return;
        const name=prompt(shared?"新建公共图片文件夹":"在我的图片中新建文件夹");
        if(!name)return;
        const form=new FormData();form.append("name",name);
        try{
            const data=await post("gallery/folders"+(shared?"?public=1":""),form);
            expanded.add(data.id);query.value="";
            await load(shared?"public":"我的图片");
            grid.querySelector('details[data-folder="'+data.id+'"]')?.scrollIntoView({block:"nearest"});
        }catch(e){
            status(({file_exists:"文件夹名称重复或与样本集重名。",file_name:"名称不合法，请使用不超过 58 字节的名称。",file_full:"剩余 inode 不足。"})[e.reason]||e.message);
        }
    }
    el("albumCreate").onclick=()=>createAlbum(false);
    el("publicAlbumCreate").onclick=()=>createAlbum(true);
    function pick(shared,folder=null){
        publicUpload=shared;destinationFolder=folder;picker.click();
    }
    el("galleryAdd").onclick=()=>pick(false);
    el("galleryPublicAdd").onclick=()=>pick(true);
    picker.onchange=async()=>{
        if(saving||!picker.files.length)return;
        const destination=publicUpload?"公共上传":"我的图片";
        if(publicUpload&&!confirm("将 "+picker.files.length+" 张图片加入公共图片库？所有账户都能查看和使用。")){
            picker.value="";return;
        }
        saving=true;el("galleryAdd").disabled=el("galleryPublicAdd").disabled=true;count();
        let done=0;
        try{
            for(const file of picker.files){
                status("保存中 "+(done+1)+" / "+picker.files.length);
                const form=new FormData();form.set("image",file);
                await post((publicUpload?"gallery/public":"gallery")+(destinationFolder?"?folder="+destinationFolder:""),form);done++;
            }
            query.value="";expanded.add(destinationFolder||(publicUpload?"公共上传":"private"));await load(destination);
        }catch(e){
            const reason=e.message;
            if(done)await load(destination).catch(()=>{});
            status("已保存 "+done+" 张。"+reason);
        }finally{picker.value="";saving=false;el("galleryAdd").disabled=el("galleryPublicAdd").disabled=false;count();}
    };
    modal.addEventListener("cancel",e=>{if(saving)e.preventDefault();});
    modal.querySelector("[data-close]").onclick=()=>{if(!saving)modal.close();};
    el("galleryUse").onclick=()=>{
        window.chooseLibrary([...selected.values()]);
        modal.close();setView("workbench");
        el("toolsToggle").setAttribute("aria-expanded","true");
        el("selectedLibrary").focus();
    };

    // Put explanations next to the heading. Keep live values and errors visible.
    let seq=0;
    function info(host,note){
        const button=create("button","i");
        button.type="button"; button.className="info-dot";
        button.setAttribute("aria-label",(host.getAttribute("aria-label")||host.textContent.trim()||"功能")+"说明");
        note.id ||= "explain-"+(++seq);
        button.setAttribute("aria-controls",note.id);
        button.setAttribute("aria-expanded","false");
        note.classList.add("explanation");
        button.onclick=e=>{
            e.preventDefault();e.stopPropagation();
            const show=!note.classList.contains("expanded");
            note.classList.toggle("expanded",show);
            button.setAttribute("aria-expanded",String(show));
        };
        if(host.matches("h1,h2,h3") && host.id){
            const bar=create("div");bar.className="help-title";
            host.replaceWith(bar);bar.append(host,button);
        }else host.append(button);
        const update=()=>button.hidden=note.hidden||!note.textContent.trim();
        new MutationObserver(update).observe(note,{childList:true,subtree:true,attributes:true,attributeFilter:["hidden"]});
        update();
        return button;
    }
    window.testInfo=(host,question,datasets)=>{
        const note=create("dl");
        note.className="tc-test-info";
        const names=[...new Set(datasets.filter(Boolean))];
        if(question)note.append(create("dt","问题"),create("dd",question));
        if(names.length)note.append(create("dt","数据集建议"),create("dd",names.join("、")));
        const button=info(host,note);
        button.setAttribute("aria-label",names.length?"查看问题和数据集建议":"查看问题");
        if(host.matches("summary")){
            button.addEventListener("click",()=>{
                if(note.classList.contains("expanded"))host.parentElement.open=true;
            });
        }
        return note;
    };
    // Dynamic panels use the same keyboard-accessible disclosure as the workspace.
    window.helpNote=(label,text)=>{
        const block=create("div"), heading=create("span",label), note=create("p",text);
        block.className="context-help";
        block.append(heading,note);
        info(heading,note);
        return block;
    };
    for(const [title,note] of [["preferencesTitle","appearanceHelp"],["albumTitle","albumHelp"],["vaultTitle","vaultHelp"]]){
        info(el(title),el(note));
    }
    info(el("mounts").querySelector("summary"),el("mountHelp")).addEventListener("click",e=>{
        if(e.currentTarget.getAttribute("aria-expanded")==="true")el("mounts").open=true;
    });
    info(el("memoryPanel").querySelector(".monitor-heading h2"),el("hostHelp"));
    info(el("filePath"),el("fileHelp"));
    info(el("layoutHelp"),el("layoutExplanation"));
    info(el("quotaTitle"),el("quotaRequest").querySelector("p"));
    info(el("goalForm"),el("goalHint"));
    info(el("policyControl"),el("policyHint"));
    for(const note of document.querySelectorAll(
        "p.muted:not([id]),#changeScope,#listHint,#emptyCopy,#capacityHint,#caseQuestion,#policyCard>p,#adminDispatch>p")){
        if(note.closest("dialog"))continue;
        let host=note.previousElementSibling;
        while(host&&!host.matches("h1,h2,h3,.heading"))host=host.previousElementSibling;
        host=host?.querySelector("h1,h2,h3")||host||note.parentElement.querySelector("h1,h2,h3");
        if(host)info(host,note);
    }
    window.addSettingHelp=(row,label,help)=>{
        const note=create("p",help), wrap=create("div");
        label.replaceWith(wrap);wrap.append(label);
        row.append(note); info(wrap,note);
    };
})();

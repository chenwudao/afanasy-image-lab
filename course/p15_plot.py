"""Generate a dependency-free paired timings chart from the verified P1.5 report."""
import json
from pathlib import Path
import sys

folder = Path(sys.argv[1] if len(sys.argv)>1 else "course/results")
data = json.loads((folder/"p15-summary.json").read_text())["matrix"]
lookup = {(r["series"], r["op"]):r["wall_ms"] for r in data}
svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1140" height="595" viewBox="0 0 1140 595" role="img">',
       '<title>不同 CPU 与执行端配置下，网格数量对端到端耗时的影响</title>',
       '<rect width="1140" height="595" fill="#f7f9f8"/>',
       '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#173438">']


def text(x,y,label,size=15,weight=400,color="#173438",anchor="start"):
    svg.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{label}</text>')


text(32,46,"一张图切成几块，端到端更快？",26,700)
text(32,79,"每行固定 CPU 核心组数与执行端数。颜色越深，完成时间越短。每行最快值加粗，单位为毫秒。",15,400,"#496569")
for col,(op,title) in enumerate([("median","中值滤波"),("gaussian","高斯模糊"),("invert","反色")]):
    left=25+col*370
    svg.append(f'<rect x="{left}" y="104" width="350" height="398" rx="11" fill="white" stroke="#d7e2e1"/>')
    text(left+16,142,title,19,600)
    text(left+16,172,"1792 × 1580" if col==0 else "1792 × 1195",14,400,"#526973")
    for j,label in enumerate(["整图","2 块","4 块","8 块"]):
        text(left+115+62*j,210,label,14,500,"#526973","middle")
    for i,label in enumerate(["diag1","diag2","diag4","pairs8"]):
        top=224+65*i
        values=[lookup[(label+"-"+g,op)] for g in ["1x1","2x1","2x2","4x2"]]
        text(left+12,top+34,f"{2**i} 核 {2**i} 端",14)
        for j,ms in enumerate(values):
            k=min(4,max(0,round((ms-300)/135)))
            color=["#066a5d","#378478","#a8cdc4","#d9e9e5","#eff5f3"][k]
            svg.append(f'<rect x="{left+85+j*62}" y="{top}" width="59" height="56" rx="4" fill="{color}"/>')
            text(left+115+j*62,top+34,round(ms),16,700 if ms==min(values) else 400,"white" if k<2 else "#173438","middle")
text(32,540,"每组在同一已预热的服务中轮换四种布局，各跑四轮，取中位数。计时从 HTTP 上传到下载完成。",15)
text(32,569,"CPU 按 Linux 可见拓扑每组选择一个逻辑 CPU。样本较少，接近的测量值不代表稳定排名。",14,400,"#526973")
(folder/"p15-paired.svg").write_text("\n".join(svg+["</g></svg>"])+"\n")

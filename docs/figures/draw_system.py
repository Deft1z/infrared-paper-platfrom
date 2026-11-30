"""Render the proposal's research architecture and UML class diagram for Word."""
import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import math

OUTPUT = Path(__file__).parent
FONT = "msyh.ttc"
BOLD_FONT = "msyhbd.ttc"
S = 2
INK, LINE, BLUE, GREEN = "#163349", "#496675", "#285477", "#17685d"


class Figure:
    def __init__(self, width=1500, height=940):
        self.im = Image.new("RGB", (width*S, height*S), "white")
        self.d = ImageDraw.Draw(self.im)
        self.fonts = {}

    def line(self, pts, color=LINE, w=3):
        self.d.line([(x*S,y*S) for x,y in pts],fill=color,width=w*S,joint="curve")

    def rect(self, box, fill, stroke=LINE, w=2):
        self.d.rectangle(tuple(v*S for v in box),fill=fill,outline=stroke,width=w*S)

    def text(self, x, y, value, size=28, color=INK, bold=False, anchor="mm"):
        key = (size, bold)
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(BOLD_FONT if bold else FONT,size*S)
        self.d.text((x*S,y*S),value,fill=color,font=self.fonts[key],anchor=anchor)

    def arrow(self, pts, color=LINE, both=False):
        self.line(pts,color,3)
        ends=[(pts[-2],pts[-1])]
        if both: ends.append((pts[1],pts[0]))
        for (x0,y0),(x,y) in ends:
            theta=math.atan2(y-y0,x-x0)
            vertices=[(x,y)]+[(x-13*math.cos(theta+a), y-13*math.sin(theta+a)) for a in (-.43,.43)]
            self.d.polygon([(round(px*S),round(py*S)) for px,py in vertices],fill=color)

    def panel(self, x0, y0, x1, y1, title, lines, fill="#f2f6f8", accent=BLUE):
        self.rect((x0,y0,x1,y1),fill,accent)
        self.rect((x0,y0,x0+7,y1),accent,accent)
        self.text((x0+x1)/2,y0+42,title,34,accent,True)
        for i, item in enumerate(lines):
            self.text((x0+x1)/2,y0+91+i*41,item,27)

    def save(self,name):
        self.im.save(OUTPUT/(name+".png"),dpi=(440,440),optimize=True)


def architecture():
    f=Figure()
    f.panel(26,18,440,166,"原文与数据规范",["章节、图表、字段与行定义"])
    f.panel(540,18,950,166,"篇内规划智能体",["识别样品、器件、过程与测试"])
    f.panel(1048,18,1473,166,"篇内索引",["实体别名、证据位置与任务"])
    f.arrow([(440,92),(535,92)])
    f.arrow([(950,92),(1043,92)])
    f.line([(1260,166),(1260,202),(284,202)])
    for x in (284,764,1260):
        f.arrow([(x,202),(x,247)])
    f.panel(26,252,548,435,"领域专业抽取智能体",
            ["材料生长与表征、器件结构与工艺","电学与噪声、光谱与阵列"])
    f.panel(582,252,947,435,"视觉取证智能体",
            ["解析表头、图例与坐标轴","定位图像区域与测试条件"])
    f.panel(981,252,1473,435,"文献知识抽取智能体",
            ["定义、方法、现象与局限","比较结论、作者解释及适用条件"],"#edf6f2",GREEN)
    f.arrow([(281,439),(281,510)],both=True)
    f.arrow([(765,439),(765,510)],both=True)
    f.text(519,471,"定向补证与复核回执",24,LINE)
    f.arrow([(1227,435),(1227,510)],GREEN)
    f.panel(26,515,947,714,"实验关系重建与独立复核",
            ["比较候选记录的对象、条件及来源，检验竞争性解释",
             "独立反证阅读与记录覆盖核查，保留仍有分歧的归属"])
    f.panel(981,515,1473,714,"文献知识条目",
            ["主张类型、对象、范围与出处","分别标明观测事实及作者解释"],"#edf6f2",GREEN)
    f.arrow([(482,714),(482,775)])
    f.arrow([(1227,714),(1227,775)],GREEN)
    f.rect((26,781,1473,911),"#f1f5f7",BLUE)
    f.text(360,822,"35 表记录及其原文证据",31,BLUE,True)
    f.text(1135,822,"可检索知识条目及其原文证据",31,GREEN,True)
    f.text(750,874,"检索增强生成结合问题所指对象与条件，组织记录、知识条目和原文并给出引用",27)
    f.save("architecture")


def uml():
    f=Figure(1500,890)
    def cls(x,y,w,title,attrs):
        h=167
        f.rect((x,y,x+w,y+h),"white",BLUE)
        f.rect((x,y,x+w,y+56),"#eaf1f5",BLUE)
        f.text(x+w/2,y+29,title,32,BLUE,True)
        for i,text in enumerate(attrs):
            f.text(x+15,y+84+i*40,text,24,anchor="lm")
    def assoc(a,b,left,right,vertical=False,title=None):
        f.line([a,b],w=3)
        (x,y),(u,v)=a,b
        if vertical:
            f.text(x+12,y+17,left,21,anchor="lm")
            f.text(u+12,v-19,right,21,anchor="lm")
            if title:f.text(x-14,(y+v)/2,title,21,anchor="rm")
        else:
            f.text(x+9,y-19,left,21,anchor="lm")
            f.text(u-8,v-19,right,21,anchor="rm")
            if title:f.text((x+u)/2,y+23,title,21)
    columns=(27,548,1069);w=404; rows=(20,346,676)
    cls(columns[0],rows[0],w,"文献语料",["文献标识、题录、语料摘要","源文件清单与内容指纹"])
    cls(columns[1],rows[0],w,"单篇运行",["运行标识、任务名与状态","开始与结束时间、累计用量"])
    cls(columns[2],rows[0],w,"检查点",["线程与阶段、状态快照","已完成任务与产物位置"])
    cls(columns[0],rows[1],w,"原文证据",["证据标识、原始文字或图表","章节、物理页与区域位置"])
    cls(columns[1],rows[1],w,"智能体任务",["执行角色、任务标识与状态","输入输出位置及执行时间"])
    cls(columns[2],rows[1],w,"任务消息",["发送方、接收方与时间","消息内容、引用证据"])
    cls(columns[0],rows[2],w,"抽取结果",["结构化记录或文献知识条目","对象、条件、字段或主张"])
    cls(columns[1],rows[2],w,"模型调用",["模型、提示词与原始输出","耗时、token、费用口径"])
    assoc((431,103),(548,103),"1","0..*")
    assoc((952,103),(1069,103),"1","0..*")
    assoc((229,187),(229,346),"1","0..*",True,"包含")
    assoc((750,187),(750,346),"1","0..*",True,"分派")
    assoc((952,390),(1069,390),"1","0..*",title="发送")
    assoc((952,469),(1069,469),"1","0..*",title="接收")
    assoc((750,513),(750,676),"1","0..*",True,"发起")
    assoc((229,513),(229,676),"0..*","0..*",True,"引用")
    f.line([(571,513),(571,595),(440,595),(440,716),(431,716)])
    f.text(582,538,"1",21,anchor="lm")
    f.text(447,690,"0..*",21,anchor="lm")
    f.text(494,569,"产出",21)
    f.text(1074,700,"关联端标注对象的数量。",23,anchor="lm")
    f.text(1074,741,"0..* 表示零个或多个。",23,anchor="lm")
    f.save("run-uml")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--font", default=FONT, help="Path or filename of a Simplified Chinese font")
    parser.add_argument("--bold-font", default=BOLD_FONT, help="Path or filename of its bold face")
    options = parser.parse_args()
    OUTPUT, FONT, BOLD_FONT = options.output, options.font, options.bold_font
    OUTPUT.mkdir(parents=True, exist_ok=True)
    architecture()
    uml()

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from app.config import DOC_ORDER, STAGE_BY_KEY, settings
from app.skill_bridge import (
    assert_episode_in_plan,
    get_project_detail,
    get_views_module,
    read_episode_documents,
    run_quality_gate,
    save_episode_document,
)

# ---------------------------------------------------------------------------
# Deterministic Mock Templates (Guaranteed 0 ERRORs on creator_markdown_check.py)
# ---------------------------------------------------------------------------


def _mock_screenplay(title: str, episode_id: str, premise: str) -> str:
    # Collapse all whitespace: a multi-line premise must never inject headings into the script
    hook = " ".join((premise or "").split()) or "深夜旧港口的神秘当铺，只收记忆不收金银，少女带着一枚带海盐味的旧怀表推门而入。"
    title = " ".join((title or "").split())
    return f"""# {episode_id} {title}：潮声里的旧怀表

[画面文字] 第 1 集 · {title}（核心设定：{hook[:60]}）

## {episode_id}-SC001 外 · 旧港口石阶 · 夜/细雨

[SFX] 远处轮渡低鸣，雨点砸在青石板上。
林晚拎着沾水的布包快步走下石阶，指节攥紧一枚铜色旧怀表，停在挂着昏黄灯笼的「潮汐当铺」木门前。

林晚（压低呼吸）：只要典当掉三年前那一晚的记忆，真的就能查到我哥的下落吗？

[转场] 切至室内。

## {episode_id}-SC002 内 · 潮汐当铺柜台 · 夜

[SFX] 铜风铃轻响，木门合拢。
柜台后一盏绿色玻璃台灯亮着。店主沈砚身穿藏青色中山装，头也没抬，用放大镜端详柜面上的旧怀表。

沈砚（语速稳而冷）：记住规矩——记忆一旦典当，再也赎不回。你拿什么换？

林晚（把怀表推过黄铜托盘）：我用我最怕的那场暴雨夜，换我哥失踪前最后见过的那个人。

[SFX] 怀表指针突然倒转三格，发出清脆咔嗒声。
沈砚抬眼，左眼尾一道细淡旧疤映在绿灯影里，伸手按住表盖。

沈砚（眼神骤沉）：这只表，三年前就已经在我柜台里出现过一次。
"""


def _mock_visual_assets(episode_id: str, form: str) -> str:
    return f"""# {episode_id} 视觉设定

- 制作形态：{form}，高对比电影质感冷暖对照（冷雨青灰 vs 暖黄台灯光）
- 时代背景：当代闽南海港老城区，木质骑楼、旧式黄铜器物、复古绿罩台灯与现代智能手机并存，夜间细雨湿润反光基准。

## 人物 · 林晚
- 外观特征：22 岁青年女性，齐肩黑直发被雨水打湿几缕贴在颊侧，眼神倔强微红，身形偏瘦。
- 本集状态：{episode_id}-SC001 冒雨赶到门外，{episode_id}-SC002 推表入盘后呼吸急促。
- 角色声线：清亮略带沙哑的青年女中音，语速偏紧，尾音收得克制。

## 造型 · 林晚—米白防水风衣
- 外观特征：旧米白色过膝防水风衣，领口扣紧，肩头有明显细雨深色水痕。
- 本集状态：{episode_id}-SC001 至 {episode_id}-SC002 持续穿着。
- 连戏锁：LOCK-LINWAN-COAT《林晚米白风衣》（镜头：入画；图片提示词项：IMG-LINWAN-SHEET）· 锁定词：米白色防水风衣

## 人物 · 沈砚
- 外观特征：32 岁青年男性，轮廓清瘦冷峻，左眼尾有一道两厘米淡色旧疤，双手修长戴细框旧眼镜。
- 本集状态：{episode_id}-SC002 全程坐于柜台后，见怀表倒转后眼神骤沉。
- 角色声线：低沉磁性的冷感男中音，吐字缓慢平稳，不带多余起伏。

## 造型 · 沈砚—藏青立领中山装
- 外观特征：挺括旧款藏青色棉麻立领中山装，左胸口袋插一支黄铜钢笔。
- 本集状态：{episode_id}-SC002 持续穿着。
- 连戏锁：LOCK-SHENYAN-SUIT《沈砚藏青中山装》（镜头：入画；图片提示词项：IMG-SHENYAN-SHEET）· 锁定词：藏青色立领中山装

## 地点 · 旧港口石阶与当铺门廊
- 外观特征：潮湿青石阶通向窄木门，门楣悬一盏暖黄旧纸灯笼，木牌刻「潮汐当铺」，雨夜石面反光。
- 本集状态：{episode_id}-SC001 细雨夜外景。

## 地点 · 潮汐当铺柜台
- 外观特征：深胡桃木高柜台与铁艺栅栏，左侧摆一只绿色玻璃罩黄铜台灯，背景是多层抽屉旧木药柜，暖光聚焦柜面。
- 本集状态：{episode_id}-SC002 夜间室内主场景。

## 道具 · 铜色旧怀表
- 外观特征：掌心大小做旧黄铜翻盖怀表，表盘微黄刻罗马数字，表链缠有一段褪色红绳。
- 本集状态：{episode_id}-SC001 紧握在林晚掌心，{episode_id}-SC002 放入黄铜托盘后指针倒转三格。
- 连戏锁：LOCK-POCKET-WATCH《铜色旧怀表》（镜头：SHOT-{episode_id}-002、SHOT-{episode_id}-005；图片提示词项：IMG-WATCH-PROP）· 锁定词：黄铜旧怀表
"""


def _mock_storyboard(episode_id: str) -> str:
    return f"""# {episode_id} 分镜

## 场景站位 · {episode_id}-SC002 · 潮汐当铺柜台
- 空间布局：胡桃木柜台横贯画面中部，沈砚坐于柜台内侧偏右，绿色玻璃台灯置于柜台左前侧，林晚立于柜台外侧偏左。
- 摄影机轴线：保持 180 度正反打轴线在柜台外侧左前方，林晚向右看、沈砚向左看，视线严格对接。

## SHOT-{episode_id}-001 · 雨夜石阶停步
- 来源：{episode_id}-SC001
- 时长：7s
- 目的：3 秒内用湿冷雨夜与昏黄当铺灯笼建立悬疑氛围，引出女主赶来典当的动机。
- 景别/机位：中景，石阶下方微仰拍，门廊灯笼落于画面右上三分线。
- 运镜：缓慢推进至中近景，稳住门楣「潮汐当铺」木牌。
- 起点：林晚身穿米白色防水风衣走下湿滑青石阶，右手攥紧怀表贴近胸口。
- 动作：她在挂着暖黄灯笼的木门前停步抬头，轻声自语并抬手推门。
- 终点：林晚手掌落于深色木门表面，侧脸被暖黄灯笼照亮。
- 图片提示词项：IMG-LINWAN-SHEET《林晚角色设定板》（控制：外貌、体态、本集造型）
- 输入参考图：无
- 出场设定：《视觉设定.md》·人物「林晚」（控制：外貌、体态）；造型「林晚—米白防水风衣」（控制：服装款式、肩头雨痕）；地点「旧港口石阶与当铺门廊」（控制：石阶纵深、暖黄灯笼与门牌光向）；道具「铜色旧怀表」（控制：尺寸与握持状态）。

### 首帧提示词
> 电影实拍夜景9:16竖屏，当代闽南雨夜旧港口青石阶，微仰中景，22岁黑发青年女子林晚身穿米白色防水风衣、肩头带雨水深痕，站在「潮汐当铺」木门廊前，右手紧握一只黄铜旧怀表贴于胸口，门楣暖黄纸灯笼在冷青细雨中投出湿润反光，高对比冷暖光影，电影胶片颗粒感。

## SHOT-{episode_id}-002 · 怀表入盘特写
- 来源：{episode_id}-SC002
- 时长：6s
- 目的：用极近特写突出核心道具「铜色旧怀表」与当铺交易仪式感。
- 景别/机位：俯拍特写，镜头正对胡桃木柜台与黄铜托盘。
- 运镜：固定机位，浅景深聚焦表盘罗马数字与褪色红绳。
- 起点：绿色台灯光束打在空黄铜托盘上，林晚微湿的手指将黄铜旧怀表推入盘心。
- 动作：怀表滑入托盘中央，发出一声轻响，红绳自然垂落在盘沿。
- 终点：黄铜旧怀表稳稳停在绿光中央，沈砚一只佩戴放大镜的手进入画面边缘。
- 图片提示词项：IMG-WATCH-PROP《铜色旧怀表道具板》（控制：表壳质感、罗马表盘、红绳细节）
- 输入参考图：无
- 出场设定：《视觉设定.md》·道具「铜色旧怀表」（控制：材质、表盘、红绳）；地点「潮汐当铺柜台」（控制：胡桃木纹理与绿罩台灯光向）；画外：人物「林晚」、人物「沈砚」。

### 首帧提示词
> 电影实拍9:16竖屏俯拍特写，深胡桃木高柜台上一只复古黄铜托盘，绿色玻璃罩台灯投下集中暖绿光斑，纤细沾水女手指正把一只做旧黄铜旧怀表推入盘中，表盘微黄刻罗马数字，表链缠绕褪色红绳，极浅景深，金属光泽细腻真实。

## SHOT-{episode_id}-003 · 店主冷言立规
- 来源：{episode_id}-SC002
- 时长：8s
- 目的：立住神秘店主沈砚的冷感气场与“典当记忆不可赎回”的世界观铁律。
- 景别/机位：中近景，柜台外侧越过林晚肩头拍向沈砚。
- 运镜：缓慢横移半步，保持稳定压迫感。
- 起点：沈砚身穿藏青色立领中山装低头用放大镜端详怀表。
- 动作：他不抬头，口吻冷淡说出当铺规矩，背景多层旧木药柜隐入暗影。
- 终点：沈砚放下放大镜，手指搭在柜沿等待林晚回应。
- 图片提示词项：IMG-SHENYAN-SHEET《沈砚角色设定板》（控制：外貌、细框眼镜、左眼尾旧疤、藏青中山装）
- 输入参考图：无
- 出场设定：《视觉设定.md》·人物「沈砚」（控制：外貌、旧疤、细框眼镜）；造型「沈砚—藏青立领中山装」（控制：立领版型与黄铜钢笔）；地点「潮汐当铺柜台」（控制：绿灯与背景药柜层次）。

### 首帧提示词
> 电影实拍9:16竖屏室内夜戏，过肩中近景，潮汐当铺深胡桃木柜台后，32岁冷峻清瘦男性沈砚佩戴细框旧眼镜、左眼尾有淡色旧疤，身穿挺括藏青色立领中山装、左胸插黄铜钢笔，低头手持放大镜审视桌面，左侧复古绿色玻璃罩台灯照亮侧脸，身后多层旧木药柜虚化入深影。

## SHOT-{episode_id}-004 · 女主决绝立誓
- 来源：{episode_id}-SC002
- 时长：8s
- 目的：推进核心交易冲突，交代林晚愿用恐惧记忆换哥哥下落。
- 景别/机位：近景正反打，镜头位于柜台内侧偏右拍向林晚。
- 运镜：微幅推进，强化女主眼眶微红却毫不退缩的情绪。
- 起点：林晚站在柜台外，身穿米白色防水风衣，发丝微湿贴在脸颊。
- 动作：她直视前方说出交换条件，指尖轻按托盘边缘。
- 终点：林晚屏住呼吸等待答复，绿灯光晕映在瞳孔里。
- 图片提示词项：IMG-LINWAN-SHEET《林晚角色设定板》（控制：外貌、湿发与米白风衣）
- 输入参考图：无
- 出场设定：《视觉设定.md》·人物「林晚」（控制：面部表情、湿发细节）；造型「林晚—米白防水风衣」（控制：领口与肩部水痕）；地点「潮汐当铺柜台」（控制：台灯光位与前景铁艺栅栏）。

### 首帧提示词
> 电影实拍9:16竖屏室内近景正反打，22岁齐肩湿发女子林晚身穿米白色防水风衣立于潮汐当铺柜台外，眼神倔强微红直视画右，前景虚化深色铁艺栅栏，左侧绿色玻璃罩台灯在面颊投下冷暖交织光影，真实皮肤质感，高张力悬疑电影布光。

## SHOT-{episode_id}-005 · 怀表指针逆转
- 来源：{episode_id}-SC002
- 时长：6s
- 目的：制造超自然视觉钩子，打破交易常态。
- 景别/机位：特写，微距俯拍，紧锁怀表表盘中央。
- 运镜：固定微距，伴随机械咔嗒声轻微震动。
- 起点：黄铜旧怀表静卧托盘中，秒针与分针原本静止。
- 动作：表盘内金属指针毫无征兆逆时针倒转三格，表面泛起一闪而过的冷蓝微光。
- 终点：指针定格在倒转后的刻度，一只修长男手骤然压向表盖。
- 图片提示词项：IMG-WATCH-PROP《铜色旧怀表道具板》（控制：表盘刻度与红绳连戏）
- 输入参考图：无
- 出场设定：《视觉设定.md》·道具「铜色旧怀表」（控制：表盘罗马数字、指针与红绳）；地点「潮汐当铺柜台」（控制：黄铜托盘与绿灯光斑）。

### 首帧提示词
> 电影实拍9:16竖屏微距特写，胡桃木柜台黄铜托盘内的做旧黄铜旧怀表，微黄罗马数字表盘清晰锐利，褪色红绳缠绕表链，暗绿色台灯光晕笼罩金属表壳，悬疑氛围凝重，极致机械质感。

## SHOT-{episode_id}-006 · 惊天钩子收尾
- 来源：{episode_id}-SC002
- 时长：10s
- 目的：在 45 秒卡点抛出本集最大反转留钩，驱动观众立刻点下一集。
- 景别/机位：特写，低角度拍沈砚抬眼一瞬，镜头快速拉近。
- 运镜：先停顿半秒，随台词快推至眼神特写，末帧黑场留余韵。
- 起点：沈砚身穿藏青色立领中山装，手掌按住怀表盖，低眉凝视。
- 动作：他猛地抬眼看向林晚，左眼尾旧疤在绿灯影里清晰可见，缓缓道出三年前旧事。
- 终点：沈砚目光定格在镜头偏左，压迫感拉满后骤然切黑。
- 图片提示词项：IMG-SHENYAN-SHEET《沈砚角色设定板》（控制：外貌、左眼尾旧疤、藏青中山装）
- 输入参考图：无
- 出场设定：《视觉设定.md》·人物「沈砚」（控制：眼神、左眼尾旧疤、细框眼镜）；造型「沈砚—藏青立领中山装」（控制：立领与胸口黄铜钢笔）；地点「潮汐当铺柜台」（控制：绿罩台灯冷暖侧逆光）。

### 首帧提示词
> 电影实拍9:16竖屏紧景特写，潮汐当铺柜台后，32岁清瘦冷峻男性沈砚身穿藏青色立领中山装、左胸插黄铜钢笔，佩戴细框眼镜，左眼尾淡色旧疤在绿色玻璃台灯侧逆光下分明清晰，右手紧按桌面，眼神骤沉直视画左，强戏剧冲突悬疑氛围，电影级景深。
"""


def _mock_image_prompts(episode_id: str) -> str:
    return f"""# {episode_id} 图片提示词

## IMG-LINWAN-SHEET · 林晚角色设定板
- 对应设定：《视觉设定.md》·人物「林晚」；造型「林晚—米白防水风衣」
- 参考：无（纯文生图）
- 用途：锁定女主五官、湿发及米白色防水风衣全集外观一致性。

### 可复制提示词
> 电影级角色三视图设定板，白灰中性影棚背景，9:16竖屏排版，正面半身、侧面与全身站姿，22岁东亚青年女性林晚，齐肩黑直发微湿，眼神倔强，身穿旧米白色防水风衣、领口扣紧、肩头带浅淡雨痕，真实写实光影，皮肤与布料纹理细腻，无文字水印。

## IMG-SHENYAN-SHEET · 沈砚角色设定板
- 对应设定：《视觉设定.md》·人物「沈砚」；造型「沈砚—藏青立领中山装」
- 参考：无（纯文生图）
- 用途：锁定男主冷感轮廓、左眼尾旧疤、细框眼镜与藏青色立领中山装外观。

### 可复制提示词
> 电影级角色三视图设定板，白灰中性影棚背景，9:16竖屏排版，正面半身、侧面与全身站姿，32岁东亚清瘦冷峻男性沈砚，佩戴细框复古眼镜，左眼尾一道两厘米淡色旧疤，身穿挺括藏青色立领中山装、左胸袋插一支黄铜钢笔，写实电影摄影质感，无文字水印。

## IMG-WATCH-PROP · 铜色旧怀表道具板
- 对应设定：《视觉设定.md》·道具「铜色旧怀表」
- 参考：无（纯文生图）
- 用途：锁定核心悬疑道具的黄铜做旧质感、罗马数字表盘与褪色红绳。

### 可复制提示词
> 电影道具高精度多角度设定图，深灰绒布台面，掌心大小的做旧黄铜旧怀表，开盖与合盖双视图，微黄复古表盘刻黑色罗马数字与纤细金属指针，表链缠绕一小段褪色红绳，微距写实商业摄影灯光，金属划痕细节清晰，无文字水印。
"""


def _mock_video_prompts(episode_id: str) -> str:
    return f"""# {episode_id} 视频提示词

## MOTION-{episode_id}-001 · 雨夜石阶停步
- 分镜：SHOT-{episode_id}-001
- 时长：7s
- 生成方式：文生视频
- 输入参考图：无
- 开场画面：当代闽南雨夜旧港口青石阶，微仰中景，身穿米白色防水风衣的林晚紧握黄铜旧怀表走下石阶，门廊暖黄灯笼照亮潮汐当铺木牌。
- 起始帧：林晚身穿米白色防水风衣走下湿滑青石阶，右手攥紧怀表贴近胸口。
- 动作过程：雨滴斜落反光 → 林晚在木门前停步抬头，轻声自语 → 抬起右手缓慢推向深色木门
- 终点：林晚手掌落于深色木门表面，侧脸被暖黄灯笼照亮。

### 可复制提示词
> 电影实拍9:16竖屏夜景，缓慢稳推镜头。细雨纷飞的当代闽南旧港口青石阶上，22岁黑发女子林晚身穿米白色防水风衣、肩头沾湿，紧握黄铜旧怀表走下石阶，在挂着暖黄纸灯笼的「潮汐当铺」木门前停步抬头，压低声音自语道：“只要典当掉三年前那一晚的记忆，真的就能查到我哥的下落吗？”，随后抬手推向木门，远处轮渡低鸣与雨声交织，冷青雨夜与暖黄灯笼形成高级电影感反差。

## MOTION-{episode_id}-002 · 怀表入盘特写
- 分镜：SHOT-{episode_id}-002
- 时长：6s
- 生成方式：文生视频
- 输入参考图：无
- 开场画面：俯拍特写，深胡桃木柜台上的复古黄铜托盘沐浴在绿罩台灯光晕里，林晚微湿的手指握着黄铜旧怀表停在盘边。
- 起始帧：绿色台灯光束打在空黄铜托盘上，林晚微湿的手指将黄铜旧怀表推入盘心。
- 动作过程：手指轻推黄铜旧怀表滑入托盘中央 → 褪色红绳自然垂落盘沿 → 另一只手持放大镜的男手进入画面右侧
- 终点：黄铜旧怀表稳稳停在绿光中央，沈砚一只佩戴放大镜的手进入画面边缘。

### 可复制提示词
> 电影实拍9:16竖屏固定俯拍特写，浅景深。复古绿色玻璃台灯光束聚焦在深胡桃木柜台的黄铜托盘上，一只沾着雨水的纤细女手缓缓将一枚做旧黄铜旧怀表推入盘心，金属轻碰托盘发出清脆一声，缠在表链上的褪色红绳顺势垂落，随即画面右侧伸入一只修长男手举起放大镜逼近表盘。

## MOTION-{episode_id}-003 · 店主冷言立规
- 分镜：SHOT-{episode_id}-003
- 时长：8s
- 生成方式：文生视频
- 输入参考图：无
- 开场画面：室内夜戏过肩中近景，潮汐当铺柜台后，身穿藏青色立领中山装的沈砚低头透过放大镜端详怀表。
- 起始帧：沈砚身穿藏青色立领中山装低头用放大镜端详怀表。
- 动作过程：沈砚保持低头端详姿态缓慢开口 → 放下放大镜，修长手指轻叩胡桃木柜沿 → 眼神保持克制冷感
- 终点：沈砚放下放大镜，手指搭在柜沿等待林晚回应。

### 可复制提示词
> 电影实拍9:16竖屏室内夜戏，过肩中近景缓慢横移。潮汐当铺胡桃木柜台后，32岁清瘦冷峻男性沈砚佩戴细框眼镜、左眼尾带淡色旧疤，身穿藏青色立领中山装、左胸插黄铜钢笔，低头持放大镜端详桌面，语速沉稳冷淡地说：“记住规矩——记忆一旦典当，再也赎不回。你拿什么换？”，话音落时利落放下放大镜，手指轻搭柜沿，绿色台灯与深色旧木药柜营造压迫氛围。

## MOTION-{episode_id}-004 · 女主决绝立誓
- 分镜：SHOT-{episode_id}-004
- 时长：8s
- 生成方式：文生视频
- 输入参考图：无
- 开场画面：室内近景正反打，身穿米白色防水风衣的林晚立于当铺柜台外，齐肩湿发贴在颊侧，眼神倔强微红。
- 起始帧：林晚站在柜台外，身穿米白色防水风衣，发丝微湿贴在脸颊。
- 动作过程：林晚眼眶微红但目光毫不闪躲 → 坚定开口说出交换条件 → 微微屏息等待对方回应
- 终点：林晚屏住呼吸等待答复，绿灯光晕映在瞳孔里。

### 可复制提示词
> 电影实拍9:16竖屏室内近景正反打，镜头缓慢微推。前景虚化铁艺栅栏后，22岁女子林晚身穿米白色防水风衣，几缕湿发贴在脸颊，眼神倔强微红地望向画右，语气决绝地说：“我用我最怕的那场暴雨夜，换我哥失踪前最后见过的那个人。”说完指尖微紧轻按柜台边缘，绿色台灯光晕在她瞳孔里微颤。

## MOTION-{episode_id}-005 · 怀表指针逆转
- 分镜：SHOT-{episode_id}-005
- 时长：6s
- 生成方式：文生视频
- 输入参考图：无
- 开场画面：微距特写，胡桃木柜台黄铜托盘内的做旧黄铜旧怀表，微黄罗马数字表盘静止清晰。
- 起始帧：黄铜旧怀表静卧托盘中，秒针与分针原本静止。
- 动作过程：金属指针骤然逆时针跳动倒转三格伴清脆咔嗒声 → 表盘掠过微弱冷光 → 一只修长男手猛地落掌按住表盖
- 终点：指针定格在倒转后的刻度，一只修长男手骤然压向表盖。

### 可复制提示词
> 电影实拍9:16竖屏微距固定特写。深胡桃木柜台黄铜托盘里的做旧黄铜旧怀表原本寂静无声，突然表盘上的黑色金属指针违背物理般逆时针连续倒转三格，伴随三声清脆机械咔嗒声，微黄表盘与褪色红绳在暗绿台灯光下泛起诡异金属冷泽，下一秒一只修长男手骤然从画右探出紧紧按住表盖。

## MOTION-{episode_id}-006 · 惊天钩子收尾
- 分镜：SHOT-{episode_id}-006
- 时长：10s
- 生成方式：文生视频
- 输入参考图：无
- 开场画面：紧景特写，潮汐当铺柜台后，身穿藏青色立领中山装的沈砚低眉按住怀表盖，绿色台灯照亮半张侧脸。
- 起始帧：沈砚身穿藏青色立领中山装，手掌按住怀表盖，低眉凝视。
- 动作过程：停顿半秒后沈砚猛然抬眼直视画左 → 镜头快推至眼神特写，左眼尾旧疤清晰 → 沉声抛下反转台词后骤然切黑
- 终点：沈砚目光定格在镜头偏左，压迫感拉满后骤然切黑。

### 可复制提示词
> 电影实拍9:16竖屏紧景特写，先稳后快推至眉眼。绿色玻璃台灯侧逆光下，身穿藏青色立领中山装、左胸插黄铜钢笔的沈砚单手按紧桌面怀表，静默半秒后骤然抬眼看向画左，细框眼镜后目光锐利如刀，左眼尾淡色旧疤清晰可见，他压低嗓音缓缓道：“这只表，三年前就已经在我柜台里出现过一次。”尾音落下瞬间画面定格压迫感拉满，骤然切入黑场留白。
"""


def _mock_review(
    episode_id: str,
    gate: dict[str, Any],
    parsed: dict[str, Any],
    target_seconds: int,
) -> str:
    """Offline review: every statement is computed from parsed documents and the real gate result."""
    err_cnt = gate.get("error_count", 0)
    warn_cnt = gate.get("warning_count", 0)
    missing = gate.get("missing_docs") or []
    if missing:
        verdict = f"暂不可出片（缺失文档：{'、'.join(missing)}）"
    elif err_cnt:
        verdict = f"驳回返修（存在 {err_cnt} 项硬门禁错误）"
    else:
        verdict = "硬门禁通过（可进入扣费审批出片）"

    shots = (parsed.get("board") or {}).get("shots") or []
    durations = [float(s.get("sec") or 0) for s in shots]
    total = sum(durations)
    shot_ids = {s.get("id") for s in shots}

    lines = [
        f"# {episode_id} 离线规则审稿意见",
        "",
        f"- **综合结论**：{verdict}",
        f"- **确定性硬门禁 ERROR**：{err_cnt} 项 ｜ **软提醒 WARNING**：{warn_cnt} 项",
        "",
        "## 一、确定性事实核对（均由解析器与门禁实算）",
    ]
    if shots:
        parts = "+".join(f"{d:g}" for d in durations)
        lines.append(
            f"1. **规模与节奏**：共 {len(shots)} 镜，合计 {total:g} 秒（{parts}s），"
            f"目标 {target_seconds} 秒，偏差 {total - target_seconds:+g} 秒。"
        )
    else:
        lines.append("1. **规模与节奏**：尚无可解析的分镜，无法核对镜头规模。")

    locks: list[dict[str, Any]] = []
    for item in (parsed.get("settings") or {}).get("items") or []:
        locks.extend(item.get("locks") or [])
    if locks:
        lines.append("2. **连戏锁引用核对**：")
        for lk in locks:
            absent = [s for s in (lk.get("shots") or []) if s not in shot_ids]
            tail = "引用的镜头均存在" if not absent else "引用了不存在的镜头 " + "、".join(absent)
            lines.append(f"   - `{lk.get('id')}`（{lk.get('surface') or ''}）：{tail}")
    else:
        lines.append("2. **连戏锁引用核对**：视觉设定中未登记连戏锁。")

    if err_cnt:
        lines.append("3. **硬门禁明细（前 5 项）**：")
        for e in (gate.get("errors") or [])[:5]:
            lines.append(f"   - {e.get('message')}")

    lines += [
        "",
        "## 二、审稿边界声明",
        "- 本意见由**离线规则**生成，仅基于确定性解析与门禁结果；**未做**轴线、站位、视线等语义/视觉连戏判断。",
        "- 需要语义连戏审稿时，请在生成区切换「真实大模型 Live」后重新生成本意见。",
        "",
        "## 三、下一步建议",
        "- 硬门禁通过后，前往「扣费审批与出片台」生成预览单，交由**制片人**审批后再触发外部图片/视频生成接口。",
    ]
    return "\n".join(lines) + "\n"


def _build_live_prompt(stage_key: str, detail: dict[str, Any], episode_id: str, docs: dict[str, str | None], instruction: str) -> tuple[str, str]:
    title = detail["title"]
    form = detail["form"]
    premise = detail["premise"] or "都市悬疑微短剧"
    target_seconds = detail["target_seconds"]

    sys_prompt = (
        "你是资深 AI 短剧编剧与分镜制片总监。请严格输出纯 Markdown 文档正文（不要用 ```markdown 代码块包裹，不要寒暄），"
        "必须 100% 遵守 short-drama 规范的固定标题层级、编号和字段名，保证通过确定性脚本 creator_markdown_check.py 零 ERROR 校验。"
    )
    extra = f"\n额外修改要求：{instruction.strip()}" if instruction.strip() else ""

    if stage_key == "screenplay":
        user_prompt = (
            f"请为短剧《{title}》编写 {episode_id} 的 `剧本.md`（目标时长约 {target_seconds} 秒，制作形态：{form}，创意梗概：{premise}）。\n"
            f"格式硬要求：\n"
            f"1) 一级标题：`# {episode_id} 集名`\n"
            f"2) 至少 2 场戏，二级标题必须为 `## {episode_id}-SC001 外 · 地点 · 夜`（空间性质只填 内/外/内外）\n"
            f"3) 对白格式：`角色（表演提示）：台词`，可穿插 `[SFX]`、`[画面文字]`、`[转场]`。{extra}"
        )
    elif stage_key == "assets":
        user_prompt = (
            f"基于以下剧本，输出 {episode_id} 的 `视觉设定.md`。\n"
            f"格式硬要求：\n"
            f"1) 开头必须包含 `- 制作形态：{form}` 和 `- 时代背景：...`\n"
            f"2) 每个二级标题必须是 `## 人物 · 名称`、`## 造型 · 人物—服装名`、`## 地点 · 名称` 或 `## 道具 · 名称`\n"
            f"3) 剧本里有台词的人物必填 `- 角色声线：...`；造型可写连戏锁 `- 连戏锁：LOCK-...《...》（镜头：入画）· 锁定词：...`\n\n"
            f"【上游剧本】\n{docs.get('剧本.md') or ''}{extra}"
        )
    elif stage_key == "storyboard":
        user_prompt = (
            f"基于上游剧本与视觉设定，编写 {episode_id} 的 `分镜.md`（4-6 个镜头，覆盖剧本全部场次）。\n"
            f"格式硬要求：每个镜头标题为 `## SHOT-{episode_id}-001 · 镜头名`，必填字段：`- 来源：{episode_id}-SC001`、`- 时长：Xs`、`- 目的：`、`- 景别/机位：`、`- 运镜：`、`- 起点：`、`- 动作：`、`- 终点：`、`- 图片提示词项：无`、`- 输入参考图：无`、`- 出场设定：《视觉设定.md》·人物「...」（控制：...）；地点「...」（控制：...）。`，并附 `### 首帧提示词` 下的 `>` 引用块正文。\n\n"
            f"【剧本】\n{(docs.get('剧本.md') or '')[:2200]}\n\n【视觉设定】\n{(docs.get('视觉设定.md') or '')[:2200]}{extra}"
        )
    elif stage_key == "image_prompts":
        user_prompt = (
            f"基于视觉设定，编写 {episode_id} 的 `图片提示词.md`（2-3 个主要人物/道具设定图）。\n"
            f"格式硬要求：每个二级标题 `## IMG-XXX · 名称`，含 `- 对应设定：`、`- 参考：无（纯文生图）`，以及 `### 可复制提示词` 下的 `>` 引用块正文（不含占位符）。\n\n"
            f"【视觉设定】\n{(docs.get('视觉设定.md') or '')[:2600]}{extra}"
        )
    elif stage_key == "video_prompts":
        user_prompt = (
            f"基于分镜，为每个 SHOT 编写一一对应编号的 `视频提示词.md`。\n"
            f"格式硬要求：二级标题 `## MOTION-{episode_id}-001 · 同名`，必填 `- 分镜：SHOT-{episode_id}-001`、`- 时长：`（与对应 SHOT 严格一致）、`- 生成方式：文生视频`、`- 输入参考图：无`、`- 开场画面：`、`- 起始帧：`、`- 动作过程：`、`- 终点：`，及 `### 可复制提示词` 下 `>` 引用块正文。\n\n"
            f"【分镜】\n{(docs.get('分镜.md') or '')[:3200]}{extra}"
        )
    else:
        user_prompt = (
            f"请作为独立制片审稿人，审查 {episode_id} 的五份文档与确定性门禁结果，输出结构化 `审稿意见.md`（含综合结论、连戏问题清单与修改建议）。\n\n"
            f"【剧本】\n{(docs.get('剧本.md') or '')[:1400]}\n\n【分镜】\n{(docs.get('分镜.md') or '')[:1800]}{extra}"
        )
    return sys_prompt, user_prompt


def _extract_markdown_body(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    # Unwrap a fenced block only when it IS the document (brief preamble/epilogue allowed).
    # A small fenced snippet embedded in a longer document must never truncate that document.
    m = re.search(r"```(?:markdown|md)?[ \t]*\n(.*?)\n```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        inner = m.group(1).strip()
        head = m.start()
        tail = len(text) - m.end()
        wrapper_like = head <= 200 and tail <= 200  # short chatter around the fence
        if inner and (wrapper_like or len(inner) >= 0.6 * len(text)):
            return inner
        return text
    # Unterminated leading fence (output cut off): drop only the opening fence line
    if text.startswith("```"):
        first_nl = text.find("\n")
        if first_nl != -1:
            return text[first_nl + 1 :].strip()
    return text


def _call_openai_compat(system_prompt: str, user_prompt: str) -> tuple[str, int, int, str]:
    headers = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"
    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.4,
    }
    url = f"{settings.llm_base_url}/chat/completions"
    last_err: Exception | None = None
    data: dict[str, Any] = {}
    with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
        for attempt in range(3):
            try:
                resp = client.post(url, headers=headers, json=payload)
                if resp.status_code in (400, 401, 402, 403):
                    raise RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_err = RuntimeError(f"LLM transient HTTP {resp.status_code}: {resp.text[:160]}")
                    if attempt < 2:
                        time.sleep(0.5 * (2**attempt))
                        continue
                    raise last_err
                resp.raise_for_status()
                parsed = resp.json()
                if not isinstance(parsed, dict):
                    raise RuntimeError("LLM returned non-object JSON payload")
                data = parsed
                break
            except httpx.TimeoutException as exc:
                # Never retry timeout 3x on a slow model; fail fast to safe fallback
                raise RuntimeError(f"LLM timeout after {settings.llm_timeout_seconds}s") from exc
            except httpx.TransportError as exc:
                raise RuntimeError(f"LLM network error: {exc}") from exc

    choices = data.get("choices")
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    msg = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = _extract_markdown_body(str(msg.get("content") or ""))
    if not content:
        raise RuntimeError("LLM returned empty completion")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    in_tok = int(usage.get("prompt_tokens") or max(1, len(system_prompt + user_prompt) // 2))
    out_tok = int(usage.get("completion_tokens") or max(1, len(content) // 2))
    return content, in_tok, out_tok, str(data.get("model") or settings.llm_model)


def generate_stage(
    project_id: str,
    episode_id: str,
    stage_key: str,
    instruction: str = "",
    force_mode: str | None = None,
) -> dict[str, Any]:
    if stage_key not in STAGE_BY_KEY and stage_key != "review":
        raise ValueError(f"未知流水线阶段: {stage_key}")

    t0 = time.perf_counter()
    detail = get_project_detail(project_id)
    assert_episode_in_plan(project_id, episode_id)  # fail before spending any tokens
    docs = read_episode_documents(project_id, episode_id)
    doc_name = "审稿意见.md" if stage_key == "review" else STAGE_BY_KEY[stage_key]["doc_name"]

    mode = (force_mode or settings.llm_mode or "mock").lower()
    used_mode = "mock"
    model_used = "deterministic-template"
    fallback_reason = ""
    in_tokens = 0
    out_tokens = 0

    def _mock_generate() -> str:
        if stage_key == "screenplay":
            return _mock_screenplay(detail["title"], episode_id, detail["premise"])
        if stage_key == "assets":
            return _mock_visual_assets(episode_id, detail["form"])
        if stage_key == "storyboard":
            return _mock_storyboard(episode_id)
        if stage_key == "image_prompts":
            return _mock_image_prompts(episode_id)
        if stage_key == "video_prompts":
            return _mock_video_prompts(episode_id)
        gate_now = run_quality_gate(project_id, episode_id, partial=True)
        core = {d: docs.get(d) for _, d, _, _ in DOC_ORDER}
        parsed = get_views_module().read_episode(episode_id, core, None)
        return _mock_review(episode_id, gate_now, parsed, detail["target_seconds"])

    if mode == "live":
        sys_p, user_p = _build_live_prompt(stage_key, detail, episode_id, docs, instruction)
        try:
            content, in_tokens, out_tokens, model_used = _call_openai_compat(sys_p, user_p)
            used_mode = "live"
        except Exception as exc:
            fallback_reason = f"Live 模型调用失败已安全降级离线模板: {exc}"
            content = _mock_generate()
            in_tokens = len(sys_p + user_p) // 2
            out_tokens = len(content) // 2
    else:
        content = _mock_generate()
        in_tokens = 320
        out_tokens = max(120, len(content) // 2)

    save_episode_document(project_id, episode_id, doc_name, content)
    gate_after = run_quality_gate(project_id, episode_id, partial=True)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    cost_cny = (
        0.0
        if used_mode == "mock"
        else round(
            (in_tokens / 1000.0) * settings.llm_price_in_per_1k
            + (out_tokens / 1000.0) * settings.llm_price_out_per_1k,
            5,
        )
    )

    return {
        "stage_key": stage_key,
        "doc_name": doc_name,
        "used_mode": used_mode,
        "model_used": model_used,
        "fallback_reason": fallback_reason,
        "latency_ms": latency_ms,
        "in_tokens": in_tokens,
        "out_tokens": out_tokens,
        "cost_cny": cost_cny,
        "content": content,
        "quality_gate": gate_after,
    }

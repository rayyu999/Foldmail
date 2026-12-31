(() => {
  "use strict";
  const accounts = [
    { id: "d1", provider: "gmail", email: "lin.yu@gmail.com" },
    { id: "d2", provider: "outlook", email: "yu.lin@outlook.com" },
    { id: "d3", provider: "qq", email: "28640371@qq.com" },
  ];
  const domains = { gmail: "gmail.com", outlook: "outlook.com", qq: "qq.com", "163": "163.com", icloud: "icloud.com" };
  let serial = 0;
  const now = Date.now();
  function letter(account, minutes, name, email, subject, body, avatar, flags = "") {
    return {
      accountId: account.id, id: "example-" + (++serial),
      date: new Date(now - minutes * 60000).toISOString(),
      fromName: name, fromEmail: email, subject, body, to: account.email,
      avatar: avatar && "assets/" + avatar, unread: flags.includes("u"), starred: flags.includes("s"),
      folder: flags.includes("a") ? "archive" : "inbox",
    };
  }

  const [personal, work, family] = accounts;
  const messages = [
    {
      ...letter(personal, 6, "岛屿来信", "hello@islandletters.example", "沿着海岸线，去过一个慢周末",
        "这一期，我们去了东山岛。沿着环岛路往南，穿过一片木麻黄林，海就在转弯的地方出现了。\n\n如果你也有两天空闲，试试从南门湾出发。清早沿着堤岸走到渔港，买一碗刚出锅的海蛎面。等太阳升高，再去金銮湾看渔船慢慢靠岸。\n\n傍晚，把最后一段路留给苏峰山。靠海的那一侧有一条旧步道，走到尽头，刚好能看见灯塔亮起来。\n\n祝你有个好周末。\n阿岚 · 岛屿来信",
        "island.svg"),
      art: "assets/coast.svg",
    },
    {
      ...letter(work, 29, "陈一宁", "yining@studio.example", "下周的产品评审，时间确认一下",
        "林屿，下午好！\n\n周二上午十点大家都有空，会议室也订好了，就在三楼靠窗的那间。这次我们先看新用户第一次打开产品的流程，再讨论搜索结果怎么排。\n\n你方便把上次访谈的三条结论带过来吗？我会把它们放在开头。\n\n一宁", "chen.jpg", "us"),
      attachments: [
        { name: "产品评审清单.pdf", type: "application/pdf", size: 254120 },
        { name: "搜索排序方案.xlsx", type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", size: 65536 },
      ],
    },
    letter(personal, 63, "GitHub", "notifications@github.example", "Weekly activity · fold-studio",
      "Here’s what happened in fold-studio this week.\n\n8 pull requests merged, 3 new contributors, and 12 issues closed. The most active project was Field Notes, with updates to search and keyboard navigation.\n\nYou are receiving this email because you subscribed to weekly summaries.", "github.svg", "u"),
    letter(family, 104, "周明远", "mingyuan@post.example", "周六骑行的路线定了",
      "这次从江边出发，沿绿道骑到植物园，来回约 26 公里。\n\n早上八点半在东门集合。路上有个小咖啡店，回程可以在那里休息。记得带水和头盔。\n\n明远", "zhou.jpg"),
    letter(work, 210, "Figma", "updates@figma.example", "林语在「夏日计划」中提到了你",
      "林语留下了一条评论。\n\n“第二版的地图留白看起来更舒服。我们能把右下角的路线图例也放到这一版试试吗？”\n\n文件 · 夏日计划 / 旅行手册\n页面 · 海岸路线", "figma.svg", "u"),
    letter(personal, 282, "林可欣", "kexin@post.example", "上次聊到的那几家独立书店",
      "整理了一下上周说到的书店。\n\n旧码头边的那家主要卖摄影书，窗边能看见渡船。文庙附近的一家有满墙旧杂志，周三休息。\n\n周末想先去哪家？", "lin.jpg", "s"),
    letter(work, 517, "Notion", "team@notion.example", "团队空间 · 本周更新摘要",
      "过去一周，团队更新了 6 个页面。\n\n「十二月排期」新增了两次用户访谈。\n「项目手册」补充了审核流程。\n「素材库」整理了最新的图标源文件。", "notion.svg"),
    letter(family, 920, "许浩", "xuhao@post.example", "Re: 元旦聚餐",
      "时间没问题。我来订靠窗的长桌，到时候可以坐八个人。\n\n有人不吃辣的话提前说一声，我让餐厅把两份菜做成清淡口味。", "xu.jpg", "u"),
    letter(personal, 1440, "岛屿来信", "hello@islandletters.example", "旧车站与一场海边的雨",
      "上周的来信寄自一座小小的火车站。候车室里只剩下一条木长椅，雨顺着蓝色的屋檐落下来。\n\n我们在那里等了二十分钟，看见海面变了三种颜色。", "island.svg", "s"),
    letter(family, 1510, "周明远", "mingyuan@post.example", "照片已经洗好了",
      "上个月拍的胶卷昨天送到了。夕阳下的栈桥那张特别好看。下次见面带给你。", "zhou.jpg", "u"),
    letter(work, 1778, "陈一宁", "yining@studio.example", "访谈纪要已整理",
      "访谈纪要已经放在团队空间。最有意思的一点是，很多人习惯先搜发件人的名字，再找主题。\n\n我把相关片段都标了时间，周二可以一起听听。", "chen.jpg", "a"),
    letter(personal, 3125, "林可欣", "kexin@post.example", "书展门票已确认",
      "两张周日的票都约好了，下午一点入场。我们在展馆北门碰面。", "lin.jpg", "a"),
    { ...letter(work, 1901, "我", work.email, "整理后的采访提纲",
      "一宁，你好。\n\n提纲已经更新到共享文档，我把第三个问题拆成了两个，方便我们跟进具体操作。\n\n林屿"), folder: "sent", to: "yining@studio.example" },
    { ...letter(personal, 2410, "我", personal.email, "周末书店地址已记下",
      "可欣，周六下午两点在旧码头那家碰面，不见不散。"), folder: "sent", to: "kexin@post.example" },
    { ...letter(personal, 415, "幸运抽奖中心", "promo@lottery.example", "恭喜获得限量礼券，点击立即领取",
      "此示例邮件用于演示各账号独立的垃圾邮件视图。垃圾邮件不会出现在收件箱中，也不会自动加载外部图片。"), folder: "spam", unread: true,
      attachments: [{ name: "活动细则.pdf", type: "application/pdf", size: 41200 }] },
    { ...letter(family, 1280, "账户提醒", "notice@unknown-mail.example", "您的积分即将过期，请尽快兑换",
      "此示例邮件用于演示 QQ 邮箱下的垃圾邮件视图。打开外部链接前请务必核对地址。"), folder: "spam", unread: false },
  ];
  const updates = [
    ["周明远", "mingyuan@post.example", "集合点换到东门的咖啡店", "刚看了一下天气预报，早上可能有小雨。我们先在东门咖啡店碰面，等雨停了再走。", "zhou.jpg"],
    ["陈一宁", "yining@studio.example", "评审资料已更新", "我补了两页用户访谈记录。会上从第三页开始看就好，前两页是背景。", "chen.jpg"],
    ["岛屿来信", "hello@islandletters.example", "给你的周末散步清单", "带一个水壶，穿一双轻便的鞋。今天的目的地是离你最近的公园。", "island.svg"],
  ];
  window.FoldmailSample = {
    accounts, messages,
    next(list) {
      if (!list.length || !updates.length) return null;
      const result = letter(list[0], 0, ...updates.shift(), "u");
      result.date = new Date().toISOString();
      return result;
    },
    extra(provider, n) {
      return { provider, id: "extra-" + n, email: "sample." + n + "@" + domains[provider] };
    },
    welcome(account) {
      const msg = letter(account, 0, "Foldmail", "hello@foldmail.example", "你的示例邮箱已加入",
        "现在，你可以在统一收件箱中看到这封信。点击侧栏的邮箱地址，就能单独查看这个账号。\n\n这是本地示例，所有操作都不会影响真实邮箱。", "island.svg", "u");
      msg.date = new Date().toISOString();
      return msg;
    },
  };
})();

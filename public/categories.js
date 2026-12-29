/* Foldmail 自动分类：只在本地按发件人、主题和正文线索归类，不发送邮件内容，也不改动原邮件。
   拿不准的邮件不归类，保留在收件箱中。 */
(function () {
  'use strict';

  const CATEGORIES = [
    { id: 'notice', label: '通知', icon: 'bell' },
    { id: 'news', label: '资讯', icon: 'newspaper' },
    { id: 'bill', label: '账单', icon: 'receipt' },
    { id: 'social', label: '社交', icon: 'users' },
    { id: 'promo', label: '推广', icon: 'megaphone' }
  ];
  const BY_ID = new Map(CATEGORIES.map((item) => [item.id, item]));
  const rx = (...parts) => new RegExp(parts.join('|'), 'i');

  // 顺序即优先级：安全通知和社交互动最具体，账单/推广先于泛化的资讯和系统通知。
  const AUTH = rx(
    '验证码|校验码|动态码|安全码|认证码|登录验证|身份验证|两步验证|二次验证|双重验证|新设备登录|设备登录|登录提醒|登录成功|新登录|异地登录|安全提醒|安全警报|账号异常|账户异常|账号被锁定|账户被锁定|密码重置|重置密码|修改密码|确认你的邮箱|验证你的邮箱|邮箱验证|验证邮箱|恢复代码|备用代码',
    'verification code|verify (?:your )?(?:email|account|identity|address)|confirm your (?:email|account)|one[- ]time (?:code|password|passcode)|security code|passcode|authentication code|two[- ]factor|2fa',
    'sign[- ]?in (?:alert|attempt|notification|from a new)|new sign[- ]?in|new login|unusual sign[- ]?in|suspicious (?:sign[- ]?in|login|activity)|security alert|security key|new device',
    'password (?:reset|changed|updated)|reset (?:your )?password|account (?:locked|disabled)|login alert'
  );
  const SOCIAL = rx(
    '提到了你|提及了你|评论了你|回复了你|给你点了赞|赞了你的|关注了你|新的关注者|新粉丝|好友请求|好友申请|邀请你加入|加你为好友|@了你|和你成为好友',
    'mentioned you|mentioned your (?:post|comment|photo|profile|name)|commented on your|replied to your|liked your|reacted to your|started following you|new follower|friend request|sent you a friend request|tagged you|added you as a friend|shared a post with you|invited you to (?:join|follow|connect)'
  );
  const BILL = rx(
    '发票|账单|对账单|收据|电子票据|付款成功|支付成功|扣款成功|扣款通知|付款回执|退款(?:成功|通知|已|进度|金额|到账|处理|确认|回执)|申请退款|退款申请|退货(?:申请|成功|通知)|已发货|发货通知|物流更新|物流信息|运单号|已签收|已送达|待收货|派送中|已揽收|待取件|取件码|订单号|订单详情|订单确认|您的订单|你的订单|消费提醒|交易提醒|还款提醒|信用卡还款|自动续费(?:成功|提醒|通知|扣款)|续费提醒|续费成功',
    '\\binvoice\\b|\\breceipt\\b|billing statement|account statement|statement (?:is )?(?:ready|available|attached)',
    '\\border (?:confirmation|confirmed|number|#|no\\.)|\\border summary|your order (?:has been |was |is |has )?(?:shipped|delivered|on its way|ready|confirmed)|package (?:has been |was )?delivered|out for delivery|shipping (?:confirmation|update|notice)|tracking (?:number|info|details)',
    'payment (?:received|confirmation|confirmed|successful|was successful)|paid (?:successfully|in full)|refund (?:issued|processed|confirmed|receipt|confirmation)|your refund|refund of|purchase confirmation|checkout confirmation|transaction (?:alert|notification)|subscription renewal|renewal (?:notice|receipt|confirmation)|auto[- ]?renew'
  );
  const PROMO = rx(
    '优惠券|代金券|红包|折扣|特价|秒杀|限时(?:优惠|折扣|活动|特惠|抢购|特价|秒杀|福利|专享)|促销|大促|满减|立减|直降|包邮|免费试用|免费领(?:取)?|领取优惠|立即抢购|低至|买一送一|会员专享|双十一|双11|双12|黑五|年货节|618|狂欢|爆款|特惠|首单优惠|领券|立省|超值',
    '\\bcoupon\\b|\\bdiscount\\b|\\bpromo(?:tion|tional)?\\b|\\bdeals?\\b|\\bsale\\b|limited[- ]time|flash sale|special offer|save (?:up to |\\d+% )|\\d+% off|free shipping|buy one get one|black friday|cyber monday|clearance|exclusive offer|shop now|order now|claim (?:your|a) (?:offer|discount|deal)|unlock (?:your|a) (?:offer|discount)|member (?:exclusive|price)'
  );
  const NEWS = rx(
    '周报|周刊|简报|资讯|快报|速递|时讯|每日要闻|今日要闻|今日新闻|新闻速览|每周精选|本周精选|本周更新|本周回顾|一周回顾|一周要闻|行业动态|每日新闻|新闻简报|第\\s*\\d+\\s*期|本期(?:看点|内容|推荐|话题|精选|导读)|这一期|上一期|下一期|上周的来信|本周来信|每周来信|周末来信|(?:本周|每周|每日|一周|月度|新闻|更新|行业).{0,6}摘要|摘要速览|行业(?:观察|洞察)|深度(?:好文|阅读)|精选文章|编辑精选|周末书单|每周书单',
    'newsletter|digest|weekly (?:roundup|summary|recap|update|updates|activity|report|newsletter)|biweekly|monthly (?:roundup|newsletter|summary|digest)|(?:daily|weekly|monthly) brief',
    "this week(?:'s|’s)? (?:newsletter|digest|updates|highlights|recap|roundup)|this week in|what happened .{0,80}this week|you are receiving this email because you subscribed|top stories|latest (?:news|stories|articles)|read more stories|editor(?:'s|’s)? picks"
  );
  const NEWS_SENDER = /来信|周刊|周报|简报|资讯|快报|速递|newsletter|digest|dispatch|gazette/i;
  const NOTICE = rx(
    '系统通知|服务通知|账户通知|账号通知|活动通知|公告|会议邀请|日历邀请|日程邀请|预约成功|预约确认|预约变更|预约取消|预约提醒|预订确认|预订成功|会议提醒|日程提醒|日程变更|开课通知|上课提醒|直播提醒|即将开始|报名成功|申请已(?:提交|通过|拒绝)|审批(?:通过|结果)|工单|系统维护|维护通知|版本更新|服务变更|账号升级|账户升级|功能上线|已加入|欢迎加入',
    'appointment (?:reminder|confirmed|confirmation|scheduled|cancelled)|reservation (?:confirmed|confirmation|details)|booking (?:confirmed|confirmation|details)|calendar (?:invite|invitation|reminder)|meeting (?:invite|invitation|reminder)|event (?:invite|invitation|reminder)|upcoming (?:meeting|event|appointment)|scheduled maintenance|maintenance (?:notice|window)|system (?:notification|notice|alert)|service (?:notification|update|notice)|account (?:update|notice|notification|status|alert)|registration (?:confirmed|confirmation)|itinerary|flight (?:confirmation|reminder)|ticket (?:confirmed|confirmation)|rsvp',
    '(?:^|\\n)(?:reminder|notification|notice|提醒|通知|公告)\\s*[:：]'
  );
  const RULES = [
    { id: 'notice', test: AUTH },
    { id: 'social', test: SOCIAL },
    { id: 'bill', test: BILL },
    { id: 'promo', test: PROMO },
    { id: 'news', test: NEWS, sender: NEWS_SENDER },
    { id: 'notice', test: NOTICE }
  ];
  const cache = new WeakMap();

  function value(v) {
    return String(v == null ? '' : v);
  }

  function classify(m) {
    if (!m || typeof m !== 'object' || m.folder === 'sent' || m.folder === 'spam') return null;
    if (cache.has(m)) return cache.get(m);
    const fromName = value(m.fromName);
    const text = [fromName, value(m.fromEmail), value(m.subject), value(m.body)].join('\n').toLowerCase();
    let result = null;
    for (const rule of RULES) {
      if (rule.test.test(text) || (rule.sender && rule.sender.test(fromName))) {
        result = BY_ID.get(rule.id) || null;
        break;
      }
    }
    if (!result) {
      const local = value(m.fromEmail).toLowerCase().split('@')[0];
      if (/^(?:notifications?|notify|alerts?|system)(?:[._+-]|$)/.test(local)) result = BY_ID.get('notice') || null;
    }
    cache.set(m, result);
    return result;
  }

  window.FoldmailCategories = {
    list: CATEGORIES,
    classify,
    get(id) { return BY_ID.get(id) || null; }
  };
})();

"use strict";

const graphPageSize = 60;
const segmenter = new Intl.Segmenter("zh", {granularity:"word"});
const ignoredTerms = new Set(("这个 那个 什么 如何 可以 需要 我们 你们 一个 这些 还是 支持 进行 使用 自己 通过 当前 以及 没有 资料 相关 内容 找到 本机 希望 可能 一下 比较 问题 已经 这样 现在 " +
  "今天 昨天 明天 最近 周一 周二 周三 周四 周五 周六 周日 周末 上午 下午 晚上 记录 时间 计划 推荐 建议 笔记 链接 文件 导入 方案 标题 课程 学习 作者 个人 另外 然后 如果 关于 为什么 怎么 有什么 注意 重点 总结 帮我 想要 " +
  "and or the to for from with this that are was you is in of on http https www com html png jpg md").split(" "));

function sceneOf(record) {
  return record.scene?.trim() || "未分类";
}

function recordTitle(record) {
  return record.title || record.question || "未命名";
}

function titleKey(title) {
  return title.trim().replace(/\.(md|markdown|txt)$/i,"").normalize("NFKC").toLowerCase();
}

function graphTerms(text) {
  const counts = new Map();
  const plain = text.replace(/\[\[[^\]]*\]\]|https?:\/\/\S+/gi," ");
  for (const part of segmenter.segment(plain)) {
    const word = part.segment.toLowerCase();
    if (!part.isWordLike || word.length < 2 || ignoredTerms.has(word) || /^\d+$/u.test(word)) continue;
    counts.set(word,(counts.get(word) || 0) + 1);
  }
  return [...counts].sort((a,b) => b[1]-a[1]).slice(0,32).map(([term]) => term);
}

// Resolve names against the whole catalog. Filtering must not make an ambiguous link look unique.
function graphTitles(records) {
  const titles = new Map();
  for (const record of records) {
    if (record.type === "turn") continue;
    const key = titleKey(recordTitle(record));
    titles.set(key,titles.has(key) ? null : record.id);
  }
  return titles;
}

function buildGraph(records, titles, selectedId, explicitOnly) {
  const sources = records.slice(0,graphPageSize).map(record => ({
    id:record.id, title:recordTitle(record), scene:sceneOf(record), type:record.type || "note",
    body:record.body || [record.question,record.answer].filter(Boolean).join("\n\n"),
    clipped:record.clipped, neighbors:new Map()
  }));
  const byId = new Map(sources.map(node => [node.id,node]));
  const selected = byId.get(selectedId);
  const links = [];
  const topics = [];
  const terms = new Map();
  function connect(a,b,reason) {
    if (a === b || !b || a.neighbors.has(b)) return;
    a.neighbors.set(b,reason);
    b.neighbors.set(a,reason);
    links.push({source:a,target:b,reason});
  }
  for (const node of sources) {
    // A generated reply can quote a whole file, including its links. Only index the user's words.
    const content = node.type === "turn" ? node.title : node.title + "\n" + node.body;
    for (const match of content.matchAll(/\[\[([^\]|#]+)[^\]]*\]\]/g)) {
      const target = byId.get(titles.get(titleKey(match[1])));
      if (!selected || node === selected || target === selected) connect(node,target,"双链");
    }
    if (explicitOnly) continue;
    if (!terms.has(node.scene)) terms.set(node.scene,new Map());
    const sceneTerms = terms.get(node.scene);
    for (const term of graphTerms(content)) {
      if (!sceneTerms.has(term)) sceneTerms.set(term,[]);
      sceneTerms.get(term).push(node);
    }
  }

  // A pair must share two specific keywords in the same scene. A single common city,
  // date or generic word is insufficient. Bound both hub size and the number of suggestions.
  const pairs = new Map();
  for (const sceneTerms of terms.values()) {
    for (const [term,members] of sceneTerms) {
      if (members.length < 2 || members.length > 8) continue;
      for (const [i,a] of members.entries()) {
        for (const b of members.slice(i+1)) {
          if (a.neighbors.has(b)) continue;
          if (selected && a !== selected && b !== selected) continue;
          if (!pairs.has(a)) pairs.set(a,new Map());
          const candidates = pairs.get(a);
          if (!candidates.has(b)) candidates.set(b,[]);
          candidates.get(b).push(term);
        }
      }
    }
  }
  const matches = [];
  for (const [a,candidates] of pairs) {
    for (const [b,common] of candidates) {
      if (common.length >= 2) matches.push({a,b,common});
    }
  }
  const groups = new Map();
  for (const {a,b,common} of matches.sort((x,y) => y.common.length-x.common.length)) {
    if (a.neighbors.size >= 6 || b.neighbors.size >= 6) continue;
    const pair = common.slice(0,2).sort();
    const key = JSON.stringify([a.scene,...pair]);
    if (!groups.has(key)) {
      if (topics.length >= graphPageSize) continue;
      const topic = {title:pair.join(" · "),type:"topic",scene:a.scene,body:"",neighbors:new Map()};
      groups.set(key,topic);
      topics.push(topic);
    }
    connect(a,groups.get(key),"共同词");
    connect(b,groups.get(key),"共同词");
  }
  let visible = sources;
  if (selected) {
    const related = new Set([selected,...selected.neighbors.keys()]);
    for (const topic of topics) {
      for (const member of topic.neighbors.keys()) related.add(member);
    }
    visible = sources.filter(node => related.has(node));
  }
  const nodes = visible.concat(topics);
  for (const node of nodes) {
    node.r = (node.type === "topic" ? 4 : 8) + Math.min(10,Math.sqrt(node.neighbors.size)*1.7);
  }
  return {nodes,links};
}

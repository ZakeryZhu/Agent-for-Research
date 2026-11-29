"""Locate a selected passage's own citations, without borrowing adjacent turns.

An archived citation is a lead, not a reading receipt. No author/title guessing
and no semantic nearest-neighbour match is used to establish this association.
"""
import json
import re

CHUNK = r'doc_[0-9a-f]{16}_chunk_\d{4,}'
MARK = re.compile(r'〔\s*(?:'+CHUNK+r'|网\d+|\[未核实 Chunk ID\]|来源待核对)\s*〕|\[未核实 Chunk ID\]')
SOURCE_QUESTION = re.compile(r'(?:哪(?:一)?(?:篇|本|个|部)|什么).{0,8}(?:文献|论文|文章|书|来源)|'
    r'(?:引用|引文|文献|这|它).{0,8}(?:出处|来源)|(?:出自|来自).{0,6}(?:哪里|哪|什么)|'
    r'\b(?:which|what)\b.{0,40}\b(?:source|paper|article|book)\b|\bsource\s+of\b',re.I)
EXPAND = re.compile(r'全部|所有|整篇|全文|三段|这几段|其他文献|其它文献|对比|比较|all\s+(?:sources|papers)|compare',re.I)


def normalize(text):
    text = MARK.sub('', text)
    text = re.sub(r'\[([^\]]+)\]\([^\n)]*\)', r'\1', text)
    text = re.sub(r'[（(][^（）()\n]{1,160}[,，]\s*(?:\d{4}[a-z]?|年份不详)[）)]', '', text)
    text = re.sub(r'[（(]书目信息待核[）)]|〔\d+〕|\[\d+\]', '', text)
    return re.sub(r'[\s*`_]+','',text)


def source_draft(turn, answer):
    def comparable(value):
        value = re.sub(r'^RESEARCH_(?:COMPLETE|STALLED):\s*','',value).strip()
        return re.sub(CHUNK,'[未核实 Chunk ID]',value)
    for m in reversed(json.loads(turn.get('original_messages_json') or '[]')):
        raw = m.get('data',{}).get('content')
        if m.get('type') in {'ai','AIMessageChunk'} and isinstance(raw,str) and comparable(raw)==comparable(answer):
            return raw
    return answer


def resolve_focus(store, task_id, question):
    task = store.get_task(task_id) or {}
    conversation = task.get('conversation_id')
    if not conversation:
        return None
    with store.connect() as db:
        selected = db.execute("SELECT quote_json FROM conversation_messages WHERE task_id=? AND role='user' ORDER BY message_id LIMIT 1",(task_id,)).fetchone()
        quote = json.loads(selected[0]) if selected and selected[0] else None
        if not quote or quote.get('conversation_id') != conversation or quote.get('source_type') != 'assistant':
            return None
        row = db.execute("SELECT * FROM conversation_messages WHERE conversation_id=? AND message_id=? AND role='assistant'",(conversation,quote.get('source_message_id'))).fetchone()
        if not row:
            return None
        archived = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_context_turns'").fetchone():
            archived = db.execute('SELECT * FROM conversation_context_turns WHERE task_id=?',(row['task_id'],)).fetchone()
    raw = source_draft(dict(archived) if archived else {}, row['content'])
    # The selected text must identify a unique contiguous passage. Bibliography
    # and other paragraphs are never added just because they share a document.
    body = re.split(r'(?im)^\s*SOURCES\s*:',raw,maxsplit=1)[0]
    blocks = re.split(r'\n\s*\n',body)
    needle = normalize(quote.get('text',''))
    matches=[]
    for start in range(len(blocks)):
        for end in range(start+1,len(blocks)+1):
            segment='\n\n'.join(blocks[start:end]);plain=normalize(segment)
            if needle and needle in plain:
                matches.append((start,end,segment));break
            if len(plain)>len(needle)*3+500:break
    # Discard supersets of the same exact match, not distinct repeated passages.
    matches=[m for m in matches if not any(n[0]>=m[0] and n[1]<=m[1] and n[:2]!=m[:2] for n in matches)]
    ids=[];online=[]
    if len(matches)==1:
        segment=matches[0][2]
        # Full paragraph selections can carry several real sources. A short
        # selection in a multi-source paragraph is deliberately not guessed.
        ids=list(dict.fromkeys(re.findall(CHUNK,segment)))
        online=list(dict.fromkeys(re.findall(r'〔网\d+〕',segment)))
        if len({cid.rsplit('_chunk_',1)[0] for cid in ids})+len(online)>1 and normalize(segment)!=needle:
            ids=[];online=[]
    return dict(source_message_id=quote['source_message_id'],source_task_id=row['task_id'],
        text=quote['text'],chunk_ids=ids,online_sources=online,
        exact=bool(ids or online),source_only=bool(SOURCE_QUESTION.search(question) and not EXPAND.search(question)))


def append_focus(message, focus):
    if not focus:
        return message
    note=('\n\n当前选区定位（程序按原消息匹配；不是新的文献证据）：\n'+
        json.dumps(focus,ensure_ascii=False,separators=(',',':'))+
        '\n只围绕用户这次选中的文字回答。这里的原稿引用仅供定位，须核查真实阅读记录与原文；'
        '没有可核查关联时明确说明，不能拿上一轮其他段落的文献填充出处。')
    if focus['source_only']:
        note+='本轮只问这段文字的出处，直接给出相应文献和必要的核对说明；不重新回答以前几轮的出处问题。'
    return message.model_copy(update={'content':message.content+note})

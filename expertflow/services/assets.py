"""资产与集成域：附件上传/读取、外部集成状态与 outbox 同步。

关键规则：
- 附件按内容 SHA-256 寻址（天然去重），只允许白名单二进制格式，
  按魔数嗅探而非信任客户端声明的 MIME，杜绝可执行文件/HTML/SVG 入库；
- 专家只能读取自己在手作业引用过的附件；
- 外部投递走 outbox 表，逐条重试并记录失败原因，不阻塞主流程。
"""
from __future__ import annotations
import base64
import hashlib
import json
import time
from ..db import audit
from ..security import Problem,require,text,role
from ..quality import crowdkit_available
from .common import one

class AssetsMixin:
    def upload(self,user,data):
        role(user,'admin');filename=text(data.get('filename'),'文件名',1,200)
        try:content=base64.b64decode(data.get('content_base64',''),validate=True)
        except (ValueError,TypeError) as exc:raise Problem(400,'附件编码无效') from exc
        require(0<len(content)<=8*1024*1024,'附件大小须为 1 B–8 MB')
        mime=None
        if content.startswith(b'\x89PNG\r\n\x1a\n'):mime='image/png'
        elif content.startswith(b'\xff\xd8\xff'):mime='image/jpeg'
        elif content.startswith(b'RIFF') and content[8:12]==b'WEBP':mime='image/webp'
        elif content.startswith(b'RIFF') and content[8:12]==b'WAVE':mime='audio/wav'
        elif content.startswith(b'ID3') or content[:2] in (b'\xff\xfb',b'\xff\xf3',b'\xff\xf2'):mime='audio/mpeg'
        require(mime,'只接受 PNG/JPEG/WebP/WAV/MP3；不接受可执行文件、HTML、SVG')
        ident=hashlib.sha256(content).hexdigest()
        with self.db.transaction(True) as c:
            (self.uploads/ident).write_bytes(content)
            c.execute('INSERT OR IGNORE INTO attachments VALUES(?,?,?,?,?,?)',(ident,filename,mime,len(content),user['id'],time.time()))
            audit(c,user['id'],'attachment.created',ident,{'size':len(content),'mime':mime})
        return {'id':ident,'mime':mime,'filename':filename,'size':len(content)}

    def attachment(self,user,ident):
        role(user,'admin','reviewer','expert')
        with self.db.transaction() as c:
            a=one(c,'attachments',ident)
            if user['role']=='expert':
                allowed=any(ident in json.loads(t['payload']).get('attachment_ids',[]) for t in c.execute("SELECT t.payload FROM tasks t JOIN assignments a ON a.task_id=t.id WHERE a.user_id=? AND a.state NOT IN ('expired','released')",(user['id'],)))
                require(allowed,'无权读取附件',403)
            return a,(self.uploads/ident).read_bytes()

    def integrations(self,user):
        role(user,'admin')
        from ..integrations import configuration
        with self.db.transaction() as c:
            return {**configuration(),'crowdkit_available':crowdkit_available(),
                    'outbox':[dict(r) for r in c.execute('SELECT id,kind,state,attempts,error,created_at,delivered_at FROM outbox ORDER BY created_at DESC LIMIT 100')],
                    'productionReady':False}

    def sync_integrations(self,user):
        role(user,'admin')
        from ..integrations import send_score
        with self.db.transaction() as c:
            items=[dict(r) for r in c.execute("SELECT * FROM outbox WHERE state!='delivered' LIMIT 5")]
        results=[]
        for item in items:
            try:
                send_score(json.loads(item['payload']));state='delivered';error=None
            except Exception as exc:state='failed';error=f'{type(exc).__name__}: {str(exc)[:300]}'
            with self.db.transaction(True) as c:
                c.execute('UPDATE outbox SET state=?,attempts=attempts+1,error=?,delivered_at=? WHERE id=?',
                 (state,error,time.time() if state=='delivered' else None,item['id']))
                audit(c,user['id'],'integration.'+state,item['id'],{'error':error})
            results.append({'id':item['id'],'state':state,'error':error})
        return {'results':results}

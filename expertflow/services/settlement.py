"""结算域：应付账本、付款批次与外部凭证核验。

关键规则：
- 本平台只记录「应付」与「已核验的外部付款凭证」，从不发起真实转账；
- 批次创建人与付款核验人必须是不同账号（双人核验），
  防止同一账号既造批次又自行确认付款；
- 外部凭证编号全库唯一，确认同批次同凭证的重试幂等返回。
"""
from __future__ import annotations
import time
from ..db import audit
from ..security import require,uid,text,role
from .common import one

class SettlementMixin:
    def ledger(self,user):
        role(user,'admin','finance','expert')
        with self.db.transaction() as c:
            where=' WHERE l.user_id=?' if user['role']=='expert' else ''
            args=(user['id'],) if where else ()
            rows=[dict(r) for r in c.execute('SELECT l.*,u.name expert_name,p.name project_name FROM ledger l JOIN users u ON u.id=l.user_id JOIN projects p ON p.id=l.project_id'+where+' ORDER BY l.created_at DESC',args)]
            batches=[] if user['role']=='expert' else [dict(r) for r in c.execute('SELECT * FROM payout_batches ORDER BY created_at DESC')]
            return {'entries':rows,'batches':batches,'currency':'CNY','payment_provider':'none',
                    'totals':{s:sum(r['amount_cents'] for r in rows if r['status']==s) for s in ('payable','batched','externally_paid')},
                    'notice':'此处为应付账本与外部付款记录，不会发起真实转账。'}

    def create_batch(self,user,data):
        role(user,'admin','finance');ids=data.get('ledger_ids')
        require(isinstance(ids,list) and 1<=len(ids)<=500 and len(set(ids))==len(ids),'请选择不重复的应付记录')
        with self.db.transaction(True) as c:
            entries=[one(c,'ledger',x) for x in ids]
            require(all(e['status']=='payable' for e in entries),'部分记录已进入结算批次，请刷新',409)
            ident=uid('pay_');total=sum(e['amount_cents'] for e in entries)
            c.execute('INSERT INTO payout_batches(id,total_cents,created_by,created_at) VALUES(?,?,?,?)',(ident,total,user['id'],time.time()))
            c.executemany("UPDATE ledger SET status='batched',batch_id=? WHERE id=?",[(ident,x) for x in ids])
            audit(c,user['id'],'payout.prepared',ident,{'count':len(ids),'total_cents':total})
        return {'id':ident,'total_cents':total}

    def confirm_batch(self,user,ident,data):
        role(user,'admin','finance');ref=text(data.get('external_ref'),'外部付款凭证编号',4,200)
        require(data.get('confirmation')=='已核验外部付款凭证','请输入“已核验外部付款凭证”进行确认')
        with self.db.transaction(True) as c:
            batch=one(c,'payout_batches',ident)
            # 同批次同凭证的重复确认直接幂等返回，视为网络重试而非第二笔付款。
            if batch['status']=='externally_paid' and batch['external_ref']==ref:return {'ok':True,'idempotent':True}
            require(batch['status']=='prepared','批次当前不能确认付款',409)
            # 双人核验：创建批次与确认凭证必须不同账号，互相制约，单账号无法自导自演一笔「已付款」。
            require(batch['created_by']!=user['id'],'批次创建人与付款核验人须为不同账号',403)
            require(not c.execute('SELECT 1 FROM payout_batches WHERE external_ref=?',(ref,)).fetchone(),'该凭证已用于另一批次',409)
            c.execute("UPDATE payout_batches SET status='externally_paid',external_ref=?,acknowledged_at=?,acknowledged_by=? WHERE id=?",(ref,time.time(),user['id'],ident))
            c.execute("UPDATE ledger SET status='externally_paid' WHERE batch_id=?",(ident,))
            audit(c,user['id'],'payout.external_acknowledgement',ident,{'reference':ref,'no_transfer_executed':True})
        return {'ok':True,'no_transfer_executed':True}

    def cancel_batch(self,user,ident):
        role(user,'admin','finance')
        with self.db.transaction(True) as c:
            b=one(c,'payout_batches',ident);require(b['status']=='prepared','只能撤销尚未确认付款的批次',409)
            c.execute("UPDATE payout_batches SET status='cancelled' WHERE id=?",(ident,))
            c.execute("UPDATE ledger SET status='payable',batch_id=NULL WHERE batch_id=?",(ident,))
            audit(c,user['id'],'payout.cancelled',ident)
        return {'ok':True}

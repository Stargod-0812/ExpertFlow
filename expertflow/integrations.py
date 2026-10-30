"""Optional integrations. Standalone mode never silently makes network requests.

LabelLLM: explicit file bridge for the inspected DataCreate/Message schema.
Crowd-Kit: optional Python aggregation runtime (see quality.py).
Langfuse: manual, consent-gated score outbox delivery to an existing trace.
"""
from __future__ import annotations
import base64
import json
import os
import urllib.request
import urllib.parse
import uuid
from .db import dumps


def configuration():
    return {
      'labelllm':{'mode':'file_bridge','live_verified':False,
                  'description':'DataCreate/Message JSONL 文件适配；未部署或 Fork LabelLLM 原站。'},
      'langfuse':{'configured':all(os.environ.get(k) for k in ('LANGFUSE_BASE_URL','LANGFUSE_PUBLIC_KEY','LANGFUSE_SECRET_KEY')),
                  'enabled':os.environ.get('EXPERTFLOW_ALLOW_EXTERNAL_SYNC')=='1','live_verified':False,
                  'base_url':os.environ.get('LANGFUSE_BASE_URL',''),
                  'description':'人工验收分数关联已有 trace；手动投递，失败保留队列。'},
      'crowdkit':{'mode':'optional_python','description':'安装后直接调用 MajorityVote；未安装时明确使用内置多数统计。'},
      'model_provider':{'configured':False,'description':'本版不调用或训练模型；导入模型预测进行独立评测。'},
      'payments':{'provider':'none','description':'仅应付账本与外部付款凭证，不执行转账。'}
    }

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        raise ValueError('拒绝跳转，防止凭据发送至其他域名')


def send_score(score):
    if os.environ.get('EXPERTFLOW_ALLOW_EXTERNAL_SYNC')!='1':
        raise RuntimeError('外部数据发送未授权；请明确设置 EXPERTFLOW_ALLOW_EXTERNAL_SYNC=1')
    base=os.environ.get('LANGFUSE_BASE_URL','').rstrip('/')
    pub=os.environ.get('LANGFUSE_PUBLIC_KEY','');secret=os.environ.get('LANGFUSE_SECRET_KEY','')
    if not (base and pub and secret):raise RuntimeError('Langfuse URL / Public Key / Secret Key 未配置')
    parsed=urllib.parse.urlparse(base)
    local=parsed.hostname in ('localhost','127.0.0.1','::1')
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        raise ValueError('LANGFUSE_BASE_URL 必须为不含凭据、路径或查询参数的服务根地址')
    if not (parsed.scheme=='https' or (local and parsed.scheme=='http')):
        raise ValueError('外部服务要求 HTTPS；仅本机服务允许 HTTP')
    # Only score and entity IDs leave the app; no source prompt or expert PII.
    # Keep the outbox payload stable across retries. Delivery is at-least-once,
    # never claimed exactly-once across all Langfuse versions.
    headers={'Content-Type':'application/json','Authorization':'Basic '+base64.b64encode(f'{pub}:{secret}'.encode()).decode()}
    request=urllib.request.Request(base+'/api/public/scores',data=dumps(score).encode(),headers=headers,method='POST')
    opener=urllib.request.build_opener(NoRedirect)
    with opener.open(request,timeout=8) as response:
        if response.status not in (200,201,202,204):raise RuntimeError(f'Langfuse HTTP {response.status}')
        response.read(100000)


def labelllm_export_row(task,payload):
    """UUIDs and send/receive contents follow upstream schemas, not OpenAI chat format."""
    stable=lambda suffix:str(uuid.uuid5(uuid.NAMESPACE_URL,'expertflow:'+task['id']+':'+suffix))
    root=stable('prompt');conversation=[{'message_id':root,'parent_id':None,'message_type':'send','content':payload['prompt'],'user_id':''}]
    for key in ('response_a','response_b'):
        if payload.get(key):conversation.append({'message_id':stable(key),'parent_id':root,'message_type':'receive','content':payload[key],'user_id':key})
    return {'questionnaire_id':stable('questionnaire'),'conversation_id':stable('conversation'),
            'prompt':'请依据任务标准独立完成评测。','conversation':conversation,'reference_evaluation':None,
            'custom':{'expertflow':{'external_id':task['external_id'],'prompt':payload['prompt'],
                                  'context':payload.get('context',''),'split':payload.get('split','train'),
                                  'trace_id':payload.get('trace_id',''),'version':task['version']}}}


def labelllm_import(content):
    """Support JSON array or JSONL. Refuse lossy multi-turn conversion."""
    content=content.strip()
    rows=json.loads(content) if content.startswith('[') else [json.loads(x) for x in content.splitlines() if x.strip()]
    if not isinstance(rows,list):raise ValueError('LabelLLM 数据须为数组或 JSONL')
    out=[]
    for index,r in enumerate(rows):
        conv=r.get('conversation',[])
        if not isinstance(conv,list):raise ValueError(f'第 {index+1} 条 conversation 无效')
        sent=[m for m in conv if m.get('message_type')=='send']
        received=[m for m in conv if m.get('message_type')=='receive']
        if len(sent)>1 or len(received)>2:raise ValueError('当前桥接仅支持单题与最多两个候选回答；多轮数据请显式转换，避免丢失上下文')
        meta=r.get('custom',{}).get('expertflow',{})
        out.append({'external_id':meta.get('external_id') or r.get('questionnaire_id') or str(uuid.uuid4()),
                    'prompt':meta.get('prompt') or (sent[0]['content'] if sent else r.get('prompt','')),
                    'response_a':received[0]['content'] if received else '',
                    'response_b':received[1]['content'] if len(received)>1 else '',
                    'context':meta.get('context',''),'split':meta.get('split','train'),'trace_id':meta.get('trace_id','')})
    return out

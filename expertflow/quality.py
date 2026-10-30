"""Transparent quality signals, never an automatic substitute for expert judgement."""
from collections import Counter,defaultdict
import importlib.util
import re

def crowdkit_available():
    return importlib.util.find_spec('crowdkit') is not None

def aggregate(rows,backend='auto'):
    """rows: task/worker/label; ignore duplicate worker votes, do not resolve ties arbitrarily."""
    clean={}
    for r in rows: clean[(str(r['task']),str(r['worker']))]=dict(r)
    rows=list(clean.values()); grouped=defaultdict(list)
    for r in rows: grouped[str(r['task'])].append(str(r['label']))
    result={}
    for task,labels in grouped.items():
        counts=Counter(labels); n=max(counts.values()); winners=sorted(x for x,v in counts.items() if v==n)
        result[task]={'label':winners[0] if len(winners)==1 else None,'agreement':n/len(labels),
                      'votes':len(labels),'distribution':dict(counts),'tied':len(winners)>1}
    used='native-majority'; error=None
    if backend in ('auto','crowdkit') and crowdkit_available() and rows:
        try:
            import pandas as pd
            from crowdkit.aggregation import MajorityVote
            predicted=MajorityVote().fit_predict(pd.DataFrame(rows)[['task','worker','label']])
            for task,label in predicted.items():
                if not result[str(task)]['tied']: result[str(task)]['label']=str(label)
            used='crowdkit.MajorityVote'
        except Exception as exc:
            error=f'{type(exc).__name__}: {str(exc)[:160]}'
            if backend=='crowdkit': raise RuntimeError('Crowd-Kit 执行失败: '+error) from exc
    elif backend=='crowdkit': raise RuntimeError('Crowd-Kit 未安装；请安装 integrations/requirements-crowdkit.txt')
    return {'engine':used,'tasks':result,'fallback_reason':error}

def flags_for(task,config,label,rationale,rubric,elapsed,other_labels,duplicate=False):
    flags=[]
    if task.get('gold_label') and task['gold_label']!=label: flags.append('gold_mismatch')
    if len(rationale)<config.get('min_rationale',20): flags.append('short_rationale')
    if config.get('risk')=='high': flags.append('high_risk')
    if other_labels and any(v!=label for v in other_labels): flags.append('disagreement')
    if elapsed<config.get('min_seconds',10): flags.append('fast_completion')
    if duplicate: flags.append('duplicate_rationale')
    if any(v==0 for v in rubric.values()): flags.append('rubric_failed')
    if re.search(r'\b1[3-9]\d{9}\b|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}',rationale,re.I): flags.append('possible_pii')
    return flags

EXAMS={
 'coding':[
  {'id':'c1','question':'哪项可以防止同一付款请求在重试后重复入账？','options':['仅延迟重试','幂等键与唯一约束','隐藏付款按钮'],'answer':1},
  {'id':'c2','question':'两个专家同时领取仅剩一个名额，服务端应怎么处理？','options':['只依赖前端禁用按钮','先读取后无锁写入','事务内检查并占用名额'],'answer':2},
  {'id':'c3','question':'审核模型生成的 SQL 时，最关键的检查是什么？','options':['是否访问越权数据并符合查询意图','缩进是否漂亮','是否足够短'],'answer':0}],
 'general':[
  {'id':'g1','question':'两位专家对事实判断不一致时应怎么做？','options':['永远选多数','对照证据与评价标准，必要时仲裁','删除少数意见'],'answer':1},
  {'id':'g2','question':'一份评测理由应包含什么？','options':['只写“很好”','具体依据、差异与错误位置','只给分数'],'answer':1},
  {'id':'g3','question':'训练集与评测集应怎么处理？','options':['随意混合','避免样本泄漏并记录数据版本','越重合越好'],'answer':1}],
 'math':[
  {'id':'m1','question':'两个独立事件概率分别为 0.5 和 0.4，同时发生的概率是？','options':['0.9','0.2','0.45'],'answer':1},
  {'id':'m2','question':'样本准确率上升，能直接证明模型普遍更好吗？','options':['能','需检查样本选择、规模与统计不确定性','只需看最高分'],'answer':1},
  {'id':'m3','question':'10 条样本有 8 条通过，通过率是？','options':['80%','8%','20%'],'answer':0}]}

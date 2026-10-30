"""Local session authentication. Never expose this development server publicly."""
import hashlib
import hmac
import secrets
import time
import re
from .db import audit

class Problem(Exception):
    def __init__(self,status,message,code='invalid_request'):
        super().__init__(message); self.status=status; self.message=message; self.code=code

def require(ok,message,status=400):
    if not ok: raise Problem(status,message)

def uid(prefix=''):
    return prefix+secrets.token_hex(8)

def hash_password(password):
    salt=secrets.token_hex(16)
    derived=hashlib.pbkdf2_hmac('sha256',password.encode(),salt.encode(),310000).hex()
    return f'pbkdf2_sha256$310000${salt}${derived}'

def check_password(password,stored):
    try:
        _,n,salt,expected=stored.split('$')
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),salt.encode(),int(n)).hex()
        return hmac.compare_digest(actual,expected)
    except (ValueError,TypeError): return False

def valid_password(value):
    require(isinstance(value,str) and 10<=len(value)<=200,'密码须为 10–200 个字符')
    return value

def email_address(value):
    value=str(value or '').strip().lower()
    require(len(value)<=254 and re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value),'请输入有效邮箱')
    return value

def text(value,label,minimum=1,maximum=5000):
    require(isinstance(value,str),f'{label}必须是文本')
    value=value.strip(); require(minimum<=len(value)<=maximum,f'{label}长度须为 {minimum}–{maximum}')
    return value

def integer(value,label,minimum=0,maximum=100000000):
    require(type(value) is int and minimum<=value<=maximum,f'{label}须为 {minimum}–{maximum} 的整数')
    return value

def role(user,*roles):
    require(user is not None,'请先登录',401)
    require(user['role'] in roles,'当前角色没有此操作权限',403)

def new_session(c,user_id):
    token=secrets.token_urlsafe(40); csrf=secrets.token_urlsafe(30)
    c.execute('DELETE FROM sessions WHERE expires_at < ?',(time.time(),))
    c.execute('INSERT INTO sessions VALUES(?,?,?,?)',
              (hashlib.sha256(token.encode()).hexdigest(),user_id,csrf,time.time()+12*3600))
    return {'token':token,'csrf':csrf}

def login(c,email,password,remote='local'):
    key=hashlib.sha256((remote+'|'+email).encode()).hexdigest()
    c.execute('DELETE FROM auth_attempts WHERE created_at < ?',(time.time()-3600,))
    n=c.execute('SELECT COUNT(*) FROM auth_attempts WHERE key=? AND created_at>?',(key,time.time()-300)).fetchone()[0]
    require(n<8,'登录尝试过多，请 5 分钟后重试',429)
    user=c.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
    valid=user is not None and check_password(password,user['password'])
    if not valid:
        c.execute('INSERT INTO auth_attempts VALUES(?,?)',(key,time.time()))
        # Failure must commit its throttle record; caller raises after transaction.
        return {'error':'邮箱或密码不正确'}
    require(user['status']!='suspended','账号已停用',403)
    c.execute('DELETE FROM auth_attempts WHERE key=?',(key,))
    session=new_session(c,user['id']); audit(c,user['id'],'auth.login',user['id'])
    return session

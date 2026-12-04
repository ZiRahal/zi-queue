sudo python3 - <<'PYEOF'
import shutil
D="/opt/zibot/current/zi"
T=D+chr(95)+"tokens.py"
W=D+chr(95)+"web.py"
U="/opt/zibot-ui/wallet.html"
def patch(path,pairs):
    s=open(path,encoding="utf-8").read()
    shutil.copy(path,path+".bak-refretire")
    for a,b in pairs:
        n=s.count(a)
        if n!=1: print("SKIP",n,a[:34]);continue
        s=s.replace(a,b);print("ok",a[:34])
    open(path,"w",encoding="utf-8").write(s)
msg="الكود ده اتقفل. الدعوة بقت: تكسب 25 توكن لما صاحبك يعمل أول تراك."
q2='"تم. صاحب الكود أخد %d توكن." % REFERRAL'
q1="'تم. صاحب الكود أخد %d توكن.' % REFERRAL"
t=open(T,encoding="utf-8").read()
qm=q2 if t.count(q2)==1 else q1
patch(T,[("REFERRAL = 100","REFERRAL = 0"),
('self.row(code, REFERRAL, "referral", uid)','None'),
(qm,'"'+msg+'"')])
patch(W,[("أي حد جديد يسجل بالكود ده، تكسب 100 توكن (مكافأة جوا التطبيق بس).","تكسب 25 توكن لما صاحبك يعمل أول تراك (لحد 10 دعوات في الشهر، مكافأة جوا التطبيق بس)."),
('var box=d.querySelector("#psclaim");box.hidden=false;','var box=d.querySelector("#psclaim");box.hidden=true;')])
patch(U,[("أي حد جديد يسجل بالكود ده تكسب توكن (مكافأة جوا التطبيق بس).","تكسب 25 توكن لما صاحبك يعمل أول تراك (لحد 10 دعوات في الشهر، مكافأة جوا التطبيق بس).")])
PYEOF
for f in /opt/zibot/current/zi?tokens.py /opt/zibot/current/zi?web.py; do sudo python3 -c 'import sys;compile(open(sys.argv[1]).read(),"x","exec")' $f && echo compile ok; done
sudo zi-deploy zi-bot
systemctl is-active zi-bot
curl -s https://studio.irahal.online/ | grep -c "تكسب 25 توكن"
curl -s https://studio.irahal.online/ | grep -c "100 توكن"

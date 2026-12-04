sudo python3 - <<'PYEOF'
import shutil
P="/opt/zibot/current/zi"+chr(95)+"web.py"
w=open(P,encoding="utf-8").read()
shutil.copy(P,P+".bak-textclean")
R=[("الأركيد · العب واكسب توكن","الألعاب · العب بالشيبس"),
("إيقاع · ذاكرة · جري · لحد 30 توكن في اليوم","شيبس للعب بس، مش فلوس ومالهاش علاقة بالتوكن"),
(">التوكن والألعاب<",">التوكن<"),
('id="psclaim" hidden>','id="psclaim" hidden style="display:none">')]
for a,b in R:
    n=w.count(a)
    if n!=1: print("SKIP",n,a[:30]);continue
    w=w.replace(a,b);print("ok",a[:30])
open(P,"w",encoding="utf-8").write(w)
PYEOF
sudo python3 -c 'import sys;compile(open(sys.argv[1]).read(),"x","exec")' /opt/zibot/current/zi?web.py && sudo zi-deploy zi-bot
systemctl is-active zi-bot
curl -s https://studio.irahal.online/ | grep -c "العب بالشيبس"
curl -s https://studio.irahal.online/ | grep -c "لحد 30 توكن"

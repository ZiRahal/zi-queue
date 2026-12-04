sudo python3 - <<'PYEOF'
import shutil
P="/opt/zibot-ui/server.py"
W="/opt/zibot/current/zi"+chr(95)+"web.py"
L=open(P,encoding="utf-8").read().split("\n")
ix=[i for i,l in enumerate(L) if l.strip()=='if p=="/arcade-old":']
if len(ix)!=1: print("SKIP server, anchor count",len(ix))
else:
    i=ix[0];d=L[i][:len(L[i])-len(L[i].lstrip())]
    shutil.copy(P,P+".bak-arcdel")
    L[i:i+1]=[d+'if p=="/arcade-old":',d+'    return self.send(404,{"error":"not found"})',d+'if False:']
    open(P,"w",encoding="utf-8").write("\n".join(L));print("server ok")
w=open(W,encoding="utf-8").read()
a=' or route.startswith("/w/arcade/")'
if w.count(a)!=1: print("SKIP app, anchor count",w.count(a))
else:
    shutil.copy(W,W+".bak-arcdel")
    open(W,"w",encoding="utf-8").write(w.replace(a,"",1));print("app ok")
PYEOF
sudo python3 -c 'import sys;compile(open(sys.argv[1]).read(),"x","exec")' /opt/zibot-ui/server.py && sudo python3 -c 'import sys;compile(open(sys.argv[1]).read(),"x","exec")' /opt/zibot/current/zi?web.py && sudo zi-deploy zibot-ui && sudo zi-deploy zi-bot
systemctl is-active zibot-ui zi-bot
curl -s -o /dev/null -D - https://studio.irahal.online/arcade-old | head -1
curl -s -o /dev/null -D - https://studio.irahal.online/arcade | head -1

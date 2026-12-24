# ruff: noqa
# fmt: off
"""Modeles assembles a l'echelle (mm). Reperes Blender : X droite, Y fond, Z haut."""
import bpy, math, sys, os
from mathutils import Matrix, Vector
HERE=os.path.dirname(os.path.abspath(__file__)); GLB=os.environ.get('KICAD_GLB',HERE+'/work/glb'); OUT=os.environ.get('OUT',HERE+'/work/raw')
PAL={ # nom: (hex, metal, rugosite)
 'pcb':('#0b6b3a',.0,.5),'pcbblue':('#0d4f8b',0,.5),'pcbblack':('#17191c',0,.5),'pcbpurple':('#4a2a6a',0,.5),
 'chip':('#16181b',0,.45),'steel':('#c3c8cd',.85,.3),'dark':('#0a0b0c',0,.7),'gold':('#d9a637',.85,.3),'white':('#eeeeea',0,.5),
 'silk':('#e8ebe8',0,.7),'plastic':('#24272b',0,.5),'grey':('#7d848c',0,.55),'lightgrey':('#c9cdd1',0,.55),'red':('#c42e2a',0,.45),
 'blue':('#1d5fc4',0,.45),'green':('#2f9e55',0,.5),'yellow':('#e0b325',0,.5),'orange':('#d9782a',0,.5),'copper':('#b8713a',.8,.35),
 'screen':('#10263d',.1,.15),'ui':('#5f9fd0',0,.5),'uidim':('#33597a',0,.5),'glass':('#0b1016',.1,.12),'alu':('#a9aeb4',.8,.35),'beige':('#e9e4d3',0,.6),'solar':('#14305e',.3,.25),'warm':('#f3dc9a',0,.4),'tan':('#d8b98a',0,.6),'tint':('#c42e2a',0,.25)}
def lin(v): return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
def mat(n):
    m=bpy.data.materials.get(n)
    if m: return m
    h,me,ro=PAL[n]; m=bpy.data.materials.new(n); m.use_nodes=True; c=[lin(int(h[i:i+2],16)/255) for i in (1,3,5)]+[1]
    b=next(x for x in m.node_tree.nodes if x.type=='BSDF_PRINCIPLED'); b.inputs['Base Color'].default_value=c; b.inputs['Metallic'].default_value=me; b.inputs['Roughness'].default_value=ro; m.diffuse_color=c; return m
P=[]; PORTS=[]
def pt(rx,x,y,z,d): PORTS.append((rx,(x,y,z),d))
def fin(o,m,smooth=40):
    if m: o.data.materials.clear(); o.data.materials.append(mat(m))
    for p in o.data.polygons: p.use_smooth=True
    o.data.set_sharp_from_angle(angle=math.radians(smooth)); P.append(o); return o
def act(): return bpy.context.object
def box(x,y,z,sx,sy,sz,m,r=0,seg=2,rot=(0,0,0),vert=False):
    """x,y centre ; z = dessous. r = arrondi ; vert = seulement les aretes verticales."""
    bpy.ops.mesh.primitive_cube_add(size=1,location=(x,y,z+sz/2)); o=act(); o.scale=(sx,sy,sz); bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    if r:
        import bmesh; b=bmesh.new(); b.from_mesh(o.data); es=[e for e in b.edges if not vert or abs(e.verts[0].co.z-e.verts[1].co.z)>1e-6]
        bmesh.ops.bevel(b,geom=es,offset=r,segments=seg,profile=.5,affect='EDGES'); b.to_mesh(o.data); b.free()
    o.rotation_euler=rot; return fin(o,m)
def cyl(x,y,z,r,h,m,axis='z',n=32,r2=None):
    bpy.ops.mesh.primitive_cone_add(vertices=n,radius1=r,radius2=r if r2 is None else r2,depth=h,location=(x,y,z+h/2) if axis=='z' else (x,y,z)); o=act()
    if axis=='x': o.rotation_euler=(0,math.pi/2,0)
    if axis=='y': o.rotation_euler=(math.pi/2,0,0)
    return fin(o,m)
def sph(x,y,z,r,m,s=(1,1,1),n=24):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=n,ring_count=n//2,radius=r,location=(x,y,z)); o=act(); o.scale=s; return fin(o,m,80)
def tor(x,y,z,R,r,m,rot=(0,0,0),n=40):
    bpy.ops.mesh.primitive_torus_add(major_segments=n,minor_segments=10,major_radius=R,minor_radius=r,location=(x,y,z),rotation=rot); return fin(act(),m,80)
def txt(s,x,y,z,size,m='silk',rot=(0,0,0),align='CENTER'):
    c=bpy.data.curves.new('t','FONT'); c.body=s; c.size=size; c.align_x=align; c.align_y='CENTER'; c.resolution_u=2; o=bpy.data.objects.new('t',c); bpy.context.scene.collection.objects.link(o)
    o.location=(x,y,z); o.rotation_euler=rot; bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active=o; bpy.ops.object.convert(target='MESH'); return fin(act(),m)
def imp(n,x,y,z,rz=0,flip=0):
    b=set(bpy.data.objects); bpy.ops.import_scene.gltf(filepath=f'{GLB}/{n}.glb'); new=[o for o in bpy.data.objects if o not in b]
    M=Matrix.Translation((x,y,z))@Matrix.Rotation(math.radians(rz),4,'Z')@Matrix.Rotation(math.radians(flip),4,'X')
    for o in new:
        if o.type=='MESH': o.matrix_world=M@o.matrix_world; P.append(o)
def shell(x,y,z,w,d,h,t,m,inner='dark',face='+x'):
    """Connecteur metallique creux ouvert vers `face`."""
    ax=face[1]; s=1 if face[0]=='+' else -1
    W,D=(d,w) if ax=='x' else (w,d)
    box(x,y,z+h-t,w,d,t,m); box(x,y,z,w,d,t,m)
    if ax=='x':
        for k in(-1,1): box(x,y+k*(d/2-t/2),z,w,t,h,m)
        box(x-s*(w/2-t/2),y,z,t,d,h,m); box(x-s*w*.2,y,z+t,w*.5,d-2*t,h-2*t,inner)
    else:
        for k in(-1,1): box(x+k*(w/2-t/2),y,z,t,d,h,m)
        box(x,y-s*(d/2-t/2),z,w,t,h,m); box(x,y-s*d*.2,z+t,w-2*t,d*.5,h-2*t,inner)
def pcb(w,d,m='pcb',r=3,t=1.5,holes=()):
    box(0,0,0,w,d,t,m,r,4,vert=True)
    for x,y,R in holes: cyl(x,y,t-.02,R*1.75,.06,'gold',n=24); cyl(x,y,t,R,.08,'dark',n=24)
def smd(pts,z=1.5,m='tan',s=(1.6,.8,.7)):
    for i,(x,y) in enumerate(pts): a,b=(s[0],s[1]) if i%2 else (s[1],s[0]); box(x,y,z,a,b,s[2],m)
def ic(x,y,z,w,d,h=1,m='chip'):
    box(x,y,z,w,d,h,m,.15,1); cyl(x-w*.36,y+d*.36,z+h-.01,min(w,d)*.05,.05,'grey',n=12)
def pinrow(n,x,y,z,ax='x',rows=1,h=8.5):
    for r in range(rows):
        for i in range(n):
            a=(i-(n-1)/2)*2.54; b=(r-(rows-1)/2)*2.54; px,py=(x+a,y+b) if ax=='x' else (x+b,y+a); box(px,py,z,.64,.64,h,'gold')
    L=n*2.54; W=rows*2.54; box(x,y,z,L if ax=='x' else W,W if ax=='x' else L,2.5,'dark')
def usb2(x,y,z,c):
    shell(x,y,z,17.5,13.2,16,.5,'steel')
    for k in(.27,.73): box(x+3,y,z+16*k-1,11,11,1.9,c)
    box(x+4,y,z+7.4,9.5,12.4,1.1,'steel')
def eth(x,y,z):
    shell(x,y,z,21.3,16,13.5,.5,'steel'); box(x+8.6,y,z+9.8,3.6,6,1.6,'dark')
    for i in range(8): box(x+7.5,y-3.5+i,z+2.2,5,.4,.4,'gold')
    box(x+10.3,y-6.2,z+11,.6,2.4,1.6,'green'); box(x+10.3,y+6.2,z+11,.6,2.4,1.6,'orange')
def usbc(x,y,z,face='-y'):
    d={'-y':0,'+y':180,'-x':-90,'+x':90}[face]; imp('usb_c',x,y,z-1,d)
BCM={2:3,3:5,4:7,14:8,15:10,17:11,18:12,27:13,22:15,23:16,24:18,10:19,9:21,25:22,11:23,8:24,7:26,0:27,1:28,5:29,6:31,12:32,13:33,19:35,16:36,26:37,20:38,21:40}
def piports(cx,cy):
    def at(p): return cx+((p-1)//2-9.5)*2.54, cy+(1.27 if p%2==0 else -1.27), 9.5
    for p in range(1,41): pt(f'(pin|broche) ?#?{p}(?!\\d)',*at(p),'+z')
    for g,p in BCM.items(): pt(f'(gpio|bcm) ?{g}(?!\\d)',*at(p),'+z')
    for rx,p in (('sda',3),('scl',5),('txd?',8),('rxd?',10),('mosi',19),('miso',21),('sclk|sck',23),('ce0|cs',24),('3[.,v]3|3 ?v',1),('5 ?v|vcc|vin',2),('gnd|masse|ground',6),('gpio|pwm|data|signal',11)): pt(rx,*at(p),'+z')
def pi(v5):
    H=[(-39,24.5,1.35),(19,24.5,1.35),(-39,-24.5,1.35),(19,-24.5,1.35)]; pcb(85,56,'pcb',3,1.5,H); X=lambda x:x-42.5; Y=lambda y:y-28
    pinrow(20,X(32.5),Y(52.5),1.5,'x',2)
    if v5: eth(X(77.5),Y(10.2),1.5); usb2(X(79.3),Y(29.1),1.5,'blue'); usb2(X(79.3),Y(47),1.5,'plastic')
    else: usb2(X(79.3),Y(9),1.5,'plastic'); usb2(X(79.3),Y(27),1.5,'blue'); eth(X(77.5),Y(45.75),1.5)
    usbc(X(11.2),Y(3.2),1.5)
    for x in((25.8,39.2) if v5 else (26,39.5)): shell(X(x),Y(3),1.5,7,7.5,3.2,.35,'steel',face='-y')
    sx,sy=(29.5,32.7) if v5 else (29.2,32.5)
    if v5:
        box(X(sx),Y(sy),1.5,17,17,.8,'pcb'); box(X(sx),Y(sy),2.3,15,15,1.3,'alu',.6); txt('BCM2712',X(sx),Y(sy),3.62,2.1,'chip')
        ic(X(46.5),Y(32.7),1.5,10,14.5); ic(X(62.5),Y(29),1.5,10,10); ic(X(62),Y(12),1.5,7,7); ic(X(12.5),Y(16),1.5,6,6)
        shell(X(11),Y(40),1.5,11,13.5,1.7,.35,'steel',face='-x')
        for x in(49.5,55.5): box(X(x),Y(9),1.5,3,17,3.5,'plastic',.2); box(X(x)+.9,Y(9),5,.9,16.5,.4,'white')
        box(X(3),Y(30),1.5,3,14,2,'plastic',.2); box(X(1),Y(18.5),1.5,2.6,4.5,2,'white'); cyl(X(-.4),Y(18.5),2.5,.8,1.4,'dark','x',16)
        box(X(1.5),Y(13),1.5,1,1.8,.7,'green')
    else:
        box(X(sx),Y(sy),1.5,15,15,1.4,'alu',.6); txt('BCM2711',X(sx),Y(sy),2.95,2.0,'chip'); ic(X(45),Y(32.5),1.5,10,14.5); ic(X(62),Y(36),1.5,7,7); ic(X(60),Y(17),1.5,6,6)
        shell(X(11),Y(42),1.5,11,11,1.6,.35,'steel',face='-x'); cyl(X(54),Y(6),4.5,3.4,13.5,'dark','y'); cyl(X(54),Y(-1),4.5,1.8,1.5,'steel','y')
        box(X(45.5),Y(11.5),1.5,3,22,5,'plastic',.2); box(X(4),Y(28),1.5,3,22,5,'plastic',.2)
    box(X(2),Y(28),-1.6,11.5,12,1.4,'steel'); box(X(-1.2),Y(28),-1.2,3,11,.8,'dark')
    smd([(X(18+i*2.4),Y(20+(i%3)*1.6)) for i in range(9)]+[(X(68),Y(20+i*2.2)) for i in range(7)]+[(X(20+i*3.2),Y(45)) for i in range(11)])
    for x,y in((18,8),(33,13),(66,40)): box(X(x),Y(y),1.5,3.2,3.2,1.8,'grey',.3)
    pt('usb-?c|alim|power|pwr',X(11.2),Y(-1),3,'-y'); pt('hdmi|ecran',X(25.8),Y(-1.5),3,'-y')
    pt('ethernet|rj-?45|lan|reseau',X(88),Y(10.2 if v5 else 45.75),8,'+x'); pt('usb',X(88),Y(29.1 if v5 else 27),9,'+x'); pt('sd(?!a)|boot',X(-3),Y(28),0,'-x')
    pt('pcie|nvme|m\\.2|hat',*((X(2),Y(30),3.5,'-x') if v5 else (X(88),Y(27),13,'+x'))); pt('csi|camera|dsi',X(52),Y(9),5,'-y'); pt('wi-?fi|antenne|bluetooth',X(11),Y(42),4,'+z')
    piports(X(32.5),Y(52.5)); txt('Raspberry Pi 5' if v5 else 'Raspberry Pi 4',X(28),Y(16.2),1.56,2.7)
def raspberry_pi_5(): pi(True)
def raspberry_pi_4(): pi(False)
def raspberry_pi_zero():
    pcb(65,30,'pcb',3,1.4,[(-29,11.5,1.35),(29,11.5,1.35),(-29,-11.5,1.35),(29,-11.5,1.35)]); pinrow(20,0,11.5,1.4,'x',2); ic(-7,-1,1.4,12,12,1.1); box(12,-2,1.4,12,11,1.8,'steel',.3); shell(-20.1,-12.5,1.4,11,7.5,3.2,.35,'steel',face='-y')
    for x in(8.9,21.5): shell(x,-13,1.4,7.5,5.5,2.6,.35,'steel',face='-y')
    shell(-26,2,1.4,12,11.5,1.4,.35,'steel',face='-x'); pt('usb|alim|power',21.5,-16,3,'-y'); pt('hdmi',-20.1,-16.5,3,'-y'); pt('sd(?!a)|boot',-32,2,2,'-x'); piports(0,11.5); txt('Pi Zero 2 W',-6,6.9,1.45,2.3); smd([(-14+i*2.2,-9+(i%2)*1.6) for i in range(8)],1.4)
def pico():
    pcb(21,51,'pcb',1,1,[(-5.7,23.5,1.05),(5.7,23.5,1.05),(-5.7,-23.5,1.05),(5.7,-23.5,1.05)])
    for s in(-1,1):
        for i in range(20): y=(i-9.5)*2.54; cyl(s*8.89,y,.98,.95,.08,'gold',n=16); box(s*8.89,y,-8.5,.64,.64,10.6,'gold')
        box(s*8.89,0,-2.5,2.54,50.8,2.5,'dark')
    ic(0,-1,1,7,7); shell(0,23.7,1,7.5,5.6,2.6,.35,'steel',face='+y'); box(-3.4,12.5,1,3.4,4.4,1.7,'white',.2); cyl(-3.4,12.5,2.7,1.1,.5,'grey',n=20); ic(4,10,1,3,3); box(0,-16.5,1,10,9,1.7,'steel',.2); smd([(4.6,-7+i*2) for i in range(6)]+[(-4.9,-6+i*2) for i in range(6)],1); box(-4.5,20,1,1.6,.9,.7,'green'); txt('Pico W',0,6.6,1.05,2)
    GP={}; k=0
    for p in range(1,41):
        if p in(3,8,13,18,23,28,33,38,30,35,36,37,39,40): continue
        GP[p]=k; k+=1
        if k==23: k=26
    at=lambda p:((-8.89,(20-p)*2.54+(-9.5+0)*2.54+0) if p<=20 else (8.89,(p-21)*2.54-9.5*2.54))
    for p in range(1,41): pt(f'(pin|broche) ?#?{p}(?!\\d)',*at(p),1.2,'+z')
    for p,g in GP.items(): pt(f'(gpio|gp) ?{g}(?!\\d)',*at(p),1.2,'+z')
    for rx,p in(('sda',1),('scl',2),('3[.,v]3|3 ?v',36),('vbus|vsys|5 ?v|vcc',40),('gnd|masse',38)): pt(rx,*at(p),1.2,'+z')
    pt('usb',0,27,2,'+y')
def esp32_devkit():
    pcb(28,55,'pcbblack',1.5,1.5,[(-11.5,25,1.4),(11.5,25,1.4),(-11.5,-25,1.4),(11.5,-25,1.4)]); imp('esp32_module',0,14.5,1.5)
    for s in(-1,1):
        for i in range(15): y=(i-7)*2.54-2; cyl(s*12.2,y,1.48,.95,.08,'gold',n=16); box(s*12.2,y,-8.5,.64,.64,10.8,'gold')
        box(s*12.2,-2,-2.5,2.54,38.1,2.5,'dark')
    shell(0,-25.5,1.5,7.8,5.6,2.8,.35,'steel',face='-y')
    for x in(-7.5,7.5): box(x,-23.5,1.5,4,3.2,1.6,'steel',.2); cyl(x,-23.5,3.1,.9,.7,'dark',n=16)
    ic(0,-11,1.5,5,5); ic(-6,-13,1.5,6.5,3.5,1.6); smd([(5+(i%2)*2,-17+i*1.9) for i in range(8)]); box(7,-6,1.5,1.6,.9,.7,'red'); txt('ESP32',0,-17,1.56,2.6)
    L=['en',36,39,34,35,32,33,25,26,27,14,12,13,'gnd|masse','vin|5 ?v|vcc']; R=[23,22,1,3,21,19,18,5,17,16,4,2,15,'gnd2','3[.,v]3|3 ?v']
    for sx,col in((-1,L),(1,R)):
        for i,g in enumerate(col): pt(g if isinstance(g,str) else f'(gpio|io|d|pin|broche) ?{g}(?!\\d)',sx*12.2,(7-i)*2.54-2,1.7,'+z')
    pt('sda',12.2,3*2.54-2,1.7,'+z'); pt('scl',12.2,6*2.54-2,1.7,'+z'); pt('usb|alim',0,-28.5,3,'-y')
def arduino_nano():
    pcb(18,45,'pcbblue',.8,1.5,[(-7.4,21,.8),(7.4,21,.8),(-7.4,-21,.8),(7.4,-21,.8)])
    for s in(-1,1):
        for i in range(15): y=(i-7)*2.54; cyl(s*7.62,y,1.48,.95,.08,'gold',n=16); box(s*7.62,y,-8.5,.64,.64,10.8,'gold')
        box(s*7.62,0,-2.5,2.54,38.1,2.5,'dark')
    ic(0,-2,1.5,7,7); shell(0,19.5,1.5,7.8,9,4,.4,'steel',face='+y'); box(0,8.5,1.5,5,3.5,1.8,'steel',.2); cyl(0,8.5,3.3,1,.6,'white',n=16); pinrow(3,0,-19.5,1.5,'x',2)
    for i,c in enumerate(('green','yellow','red')): box(-3+i*3,4.6,1.5,1.6,.9,.7,c)
    txt('NANO',0,-10,1.56,2.4)
    for i in range(13): pt(f'(d|pin|broche) ?{i+1}(?!\\d)',*((7.62,(i+1-7)*2.54*1) if i<12 else (-7.62,7*2.54)),1.7,'+z')
    pt('5 ?v|vcc',-7.62,-10.2,1.7,'+z'); pt('gnd|masse',-7.62,-15.2,1.7,'+z'); pt('a0',-7.62,7.6,1.7,'+z'); pt('usb',0,25,3,'+y')
def breadboard():
    box(0,0,0,82.5,54.5,8.5,'white',.8); box(0,0,8.45,81,3,.1,'lightgrey')
    vs=[];fs=[]
    def h(x,y,s=.55,z=8.56):
        i=len(vs); vs.extend([(x-s,y-s,z),(x+s,y-s,z),(x+s,y+s,z),(x-s,y+s,z)]); fs.append((i,i+1,i+2,i+3))
    for c in range(30):
        x=(c-14.5)*2.54
        for r in range(5): h(x,3.81+r*2.54); h(x,-3.81-r*2.54)
    for g in range(5):
        for c in range(5):
            x=(g*6+c-14)*2.54
            for y in(20.6,23.1,-20.6,-23.1): h(x,y)
    me=bpy.data.meshes.new('h'); me.from_pydata(vs,[],fs); o=bpy.data.objects.new('h',me); bpy.context.scene.collection.objects.link(o); fin(o,'dark')
    for y,c in((25.4,'red'),(18.4,'blue'),(-18.4,'red'),(-25.4,'blue')): box(0,y,8.45,76,.5,.12,c)
    for i in range(0,30,5): txt(str(i+1),(i-14.5)*2.54,16.3,8.57,1.5,'grey'); txt(str(i+1),(i-14.5)*2.54,-16.3,8.57,1.5,'grey')
def battery_9v():
    box(0,0,0,26.5,17.5,46,'plastic',1.5,3); box(0,0,28,26.9,17.9,15,'copper',1.6,3); box(0,0,46,25,16,.8,'dark'); cyl(-6.3,0,46.6,3,2.2,'steel',n=24); cyl(6.3,0,46.6,4.2,2.2,'steel',n=6); pt('\\+|vcc|9 ?v|positi',-6.3,0,49,'+z'); pt('-|gnd|masse|negati',6.3,0,49,'+z'); txt('9V',0,-9,14,9,'white',(math.pi/2,0,0))
def battery_aa():
    box(0,0,0,66,61,3,'plastic',1)
    for x in(-32,32): box(x,0,0,2,61,13,'plastic',.4)
    for i in range(4):
        y=(i-1.5)*15; s=1 if i%2 else -1; cyl(-s*6,y,9.5,7,36,'plastic','x'); cyl(s*18,y,9.5,7.02,14,'copper','x'); cyl(s*26,y,9.5,2.6,2.5,'steel','x',20); cyl(-s*25,y,9.5,4,2,'steel','x',20)
    pt('\\+|vcc|5 ?v|6 ?v|rouge|positi',48,3,3,'+x'); pt('-|gnd|masse|noir|negati',48,-3,3,'+x')
    for y,c in((3,'red'),(-3,'dark')): cyl(40,y,3,.9,16,c,'x',12)
def lipo():
    box(0,0,0,60,36,6.5,'lightgrey',1.8,3); box(27,0,1,7,34,4.8,'yellow',.8); box(-8,0,6.4,34,22,.12,'white'); txt('3,7 V  2000 mAh',-8,3,6.55,3.6,'chip'); txt('LiPo',-8,-5,6.55,4.5,'chip')
    for y,c in((2,'red'),(-2,'dark')): cyl(39,y,3,.8,18,c,'x',12)
    box(50,0,.5,7,7.5,5,'white',.5)
def pi_camera():
    pcb(25,24,'pcb',2,1,[(-10.5,10,1.1),(10.5,10,1.1),(-10.5,-2.5,1.1),(10.5,-2.5,1.1)]); box(0,2.5,1,8.6,8.6,4,'plastic',.3); cyl(0,2.5,5,3.6,2,'chip'); cyl(0,2.5,7,2.4,.15,'glass'); tor(0,2.5,7,2.8,.35,'grey'); box(0,-9.3,1,21,5.5,2.6,'plastic',.2); box(0,-27,1.6,16,32,.25,'white'); box(0,-41,1.4,16,4,.5,'blue'); smd([(-8+i*2,7.6) for i in range(3)],1)
def npx(x,y,z,s=5): box(x,y,z,s,s,1.4,'white',.2); cyl(x,y,z+1.4,s*.38,.08,'warm',n=20); box(x+s*.12,y,z+1.46,s*.16,s*.16,.1,'dark')
def neopixel_ring():
    for R,r,m in((19,3.4,'pcbblack'),):
        import bmesh; b=bmesh.new(); n=64
        ring=[[b.verts.new((q*math.cos(2*math.pi*i/n),q*math.sin(2*math.pi*i/n),z)) for i in range(n)] for q,z in((22.3,0),(22.3,1.6),(15.8,1.6),(15.8,0))]
        for k in range(4):
            for i in range(n): b.faces.new((ring[k][i],ring[k][(i+1)%n],ring[(k+1)%4][(i+1)%n],ring[(k+1)%4][i]))
        me=bpy.data.meshes.new('r'); b.to_mesh(me); o=bpy.data.objects.new('r',me); bpy.context.scene.collection.objects.link(o); fin(o,m)
    for i in range(16): a=2*math.pi*i/16; npx(19*math.cos(a),19*math.sin(a),1.6)
def neopixel_strip():
    box(0,0,0,133,12,.6,'white')
    for i in range(8): x=(i-3.5)*16.6; npx(x,0,.6); box(x+6,0,.6,1.2,2,.8,'tan'); [box(x+8.3,y,.6,2.4,1.8,.08,'copper') for y in(-3.6,0,3.6)]
def stepper():
    box(0,0,0,42.3,42.3,8,'alu',3,1,vert=True); box(0,0,8,42.3,42.3,24,'chip',4,1,vert=True); box(0,0,32,42.3,42.3,8,'alu',3,1,vert=True); cyl(0,0,40,11,2,'steel'); cyl(0,0,42,2.5,20,'steel',n=24)
    for x in(-15.5,15.5):
        for y in(-15.5,15.5): cyl(x,y,39.98,1.7,.1,'dark',n=16)
    box(0,-23,1,16,5,8,'white',.4)
def hcsr04():
    pcb(45,20,'pcbblue',.5,1.6,[(-20.7,8.2,.9),(20.7,8.2,.9),(-20.7,-8.2,.9),(20.7,-8.2,.9)])
    for x in(-13,13): cyl(x,0,1.6,8,12,'steel',n=48); cyl(x,0,13.55,6.9,.1,'dark',n=40); tor(x,0,13.6,7.4,.6,'steel'); [box(x,(i-4)*1.5,13.62,2*math.sqrt(max(.1,6.8**2-((i-4)*1.5)**2)),.25,.1,'grey') for i in range(9)]
    box(0,5.5,1.6,10,3.6,3.5,'steel',1.2); [pt(r,(i-1.5)*2.54,-17,3,'-y') for i,r in enumerate(('vcc|5 ?v','trig','echo','gnd|masse'))]; txt('HC-SR04',0,1,1.65,2.1); pinrow(4,0,-9,1.6); 
    for i in range(4): box((i-1.5)*2.54,-13,2.6,.64,8,.64,'gold')
def pir():
    pcb(32,24,'pcb',.6,1.5,[(-14,0,1.1),(14,0,1.1)]); box(0,0,1.5,23,23,3,'white',.6); sph(0,0,4,11.3,'white',(1,1,.95),n=20)
    import itertools
    for k in range(4): tor(0,0,5+k*2.4,math.sqrt(max(1,11.3**2-(1+k*2.4)**2)),.18,'lightgrey',n=36)
    for i in range(3): box((i-1)*2.54,-11,-7,.64,.64,7,'gold')
def router():
    box(0,0,3,190,130,26,'white',9,4); box(0,-64.6,12,120,1.2,3,'grey')
    for i in range(5): box(-40+i*20,-65.4,12.6,5,.8,1.8,'green' if i<4 else 'orange')
    for i in range(12): box((i-5.5)*9,20,28.9,4,54,.3,'lightgrey',.1)
    for i in range(4): box(-54+i*18,64.6,7,15,1.6,12,'yellow' if i else 'blue'); box(-54+i*18,65.3,9,11,1,8,'dark')
    pt('wan|fibre|internet',-54,68,13,'+y'); pt('lan|rj-?45|ethernet|port',-36,68,13,'+y'); pt('alim|power',70,68,13,'+y'); pt('wi-?fi|antenne',82,58,140,'+z')
    cyl(70,65,13,4,2,'dark','y')
    for x in(-82,82): cyl(x,58,14,6,16,'lightgrey'); cyl(x,58,28,4.8,120,'white',r2=3.6); sph(x,58,148,3.6,'white')
def power_adapter():
    box(0,0,0,46,42,30,'white',5,4); box(0,0,30,30,30,3,'lightgrey',4,3)
    for x in(-9.5,9.5): cyl(x,0,33,2.4,8,'white',n=20); cyl(x,0,41,2.35,11,'steel',n=20)
    txt('5,1 V  5 A',0,-21.1,17,4.6,'grey',(math.pi/2,0,0)); txt('USB-C 27 W',0,-21.1,10,4.6,'grey',(math.pi/2,0,0))
    cyl(29,0,9,3.6,14,'lightgrey','x',20,1.9); tor(36,-22,9,22,1.7,'white',(0,0,0),48); 
    cyl(58,-22,9,1.7,20,'white','x',14); pt('.',90,-22,9,'+x'); box(74,-22,5,17,11,8,'white',2,3); box(86,-22,7.5,8,8.4,2.6,'steel',1.1,3)
def microsd():
    import bmesh; b=bmesh.new(); pts=[(-5.5,-7.5),(5.5,-7.5),(5.5,-1),(4.6,.2),(4.6,1.6),(5.2,2.4),(5.2,7.5),(-5.5,7.5)]
    lo=[b.verts.new((x,y,0)) for x,y in pts]; hi=[b.verts.new((x,y,1)) for x,y in pts]; b.faces.new(hi); b.faces.new(lo[::-1]); n=len(pts)
    for i in range(n): b.faces.new((lo[i],lo[(i+1)%n],hi[(i+1)%n],hi[i]))
    me=bpy.data.meshes.new('s'); b.to_mesh(me); o=bpy.data.objects.new('s',me); bpy.context.scene.collection.objects.link(o); fin(o,'chip'); box(-.2,-3.6,.98,9.6,6.4,.06,'red'); txt('64 GB',-.2,-3.6,1.05,2.4,'white'); txt('micro SD',-.2,2.6,1.02,1.7,'white'); box(0,-7,.95,10.5,.7,.2,'grey')
def ssd_nvme():
    pcb(80,22,'pcbblue',.4,.9); 
    for i in range(18):
        if i not in(12,13): box(39.2,-9.6+i*1.1,.88,3,.75,.08,'gold')
    pt('.',41,0,1,'+x'); ic(22,0,.9,12,13,1.3); ic(-2,0,.9,13,18,1.3); ic(-22,0,.9,13,18,1.3); cyl(-40,0,.88,3.4,.08,'gold',n=24); box(-8,0,2.21,40,15,.12,'white'); txt('NVMe SSD',-8,2.3,2.36,4.6,'chip'); txt('M.2 2280',-8,-4,2.36,3,'grey'); smd([(12,-8+i*2) for i in range(8)],.9)
def ssd_sata():
    box(0,0,0,100,70,7,'plastic',2,3); box(0,0,6.95,80,52,.12,'grey'); txt('SSD',0,6,7.1,18,'white'); txt('2,5" SATA',0,-14,7.1,7,'white'); box(50,-10,1.5,2,40,3.5,'dark'); [box(50.6,-26+i*2.1,2.6,1.4,1.2,.4,'gold') for i in range(16)]
def usb_plug(x,z): pt('usb|port|.',x+9,0,z+2,'+x'); shell(x,0,z,17,12,4.5,.4,'steel',inner='white')
def usb_dongle():
    box(0,0,0,42,18,9,'plastic',3,3); usb_plug(28,2.2); box(-6,0,8.95,14,7,.1,'grey'); txt('Wi-Fi',-6,0,9.1,4,'white'); cyl(-21,0,5,4.5,8,'plastic','x',24); cyl(-25,0,4,4.6,9,'dark'); cyl(-25,0,13,3.6,70,'plastic',r2=2.8); sph(-25,0,83,2.8,'plastic'); box(14,5,8.95,1.6,3,.15,'blue')
def usb_key():
    box(0,0,0,40,18,8,'blue',2.4,3); usb_plug(27,1.8); txt('64 GB',0,0,8.05,6,'white')
def fanrot(x,y,z,R,m='plastic'):
    cyl(x,y,z,R*.34,3,m)
    for i in range(7):
        a=2*math.pi*i/7; o=box(x+math.cos(a)*R*.63,y+math.sin(a)*R*.63,z+1,R*.62,R*.42,.8,m); o.rotation_euler=(.5,0,a)
def fan():
    for a in range(4): t=a*math.pi/2; o=box(18.8*math.cos(t),18.8*math.sin(t),0,2.4,40,10,'chip'); o.rotation_euler=(0,0,t)
    for x in(-16.5,16.5):
        for y in(-16.5,16.5): cyl(x,y,0,4,10,'chip',n=20); cyl(x,y,9.98,1.7,.1,'grey',n=16)
    tor(0,0,9,18.4,.9,'chip'); tor(0,0,1,18.4,.9,'chip'); fanrot(0,0,3,18,'grey'); cyl(0,0,1,6.4,5.2,'chip')
    for i in range(4): a=math.pi/4+i*math.pi/2; o=box(11*math.cos(a),11*math.sin(a),.5,16,2,1.4,'chip'); o.rotation_euler=(0,0,a)
def pi_case():
    box(0,0,0,96,70,21,'red',5,3); box(0,0,19,94,68,10,'white',5,3); cyl(-8,0,28.8,21,.4,'dark',n=48); fanrot(-8,0,27.5,19,'grey'); 
    for r in(7,13,20): tor(-8,0,29.6,r,.6,'white')
    for i in range(4): o=box(-8,0,29.2,41,1.2,.9,'white'); o.rotation_euler=(0,0,i*math.pi/4)
    for y,w,h in((-18,16,13),(1,13.5,15),(19,13.5,15)): box(47.8,y,4,1,w,h,'dark'); box(48.1,y,5.2,.8,w-2,h-2.4,'steel'); box(48.4,y,6.5,.7,w-4,h-5,'dark')
    for x,w in((-31,10),(-17,8),(-3,8)): box(x,-34.8,5,w,1,4,'dark',.3)
    box(-47.8,0,3,1,13,2.5,'dark')
def ui(x,y,z,w,h,rot=(0,0,0),M=None):
    pass
def smartphone():
    box(0,0,0,72,150,8,'chip',7,4,vert=True); box(0,0,7.95,68,146,.2,'screen',6,4,vert=True); cyl(0,67,8.12,2,.1,'dark',n=20)
    box(0,50,8.12,54,10,.1,'uidim',1,2,vert=True)
    cyl(0,14,8.12,17,.1,'uidim',n=40); cyl(0,14,8.2,11,.1,'ui',n=40)
    for i,w in enumerate((50,38,45)): box(-(54-w)/2,-20-i*11,8.12,w,5,.1,'uidim',1,2,vert=True)
    box(0,-60,8.12,54,11,.1,'ui',3,3,vert=True); box(36.2,20,3,1,22,2.5,'grey')
def _lap(dx=0,dy=0,k=1):
    n0=len(P); box(0,0,0,304,212,9,'alu',7,3,vert=True); box(0,30,8.95,262,100,.3,'plastic',2,2,vert=True); 
    for r in range(5):
        for c in range(14): box((c-6.5)*18.3,68-r*18.6,9.2,16,16,1,'chip')
    box(0,-62,8.95,110,64,.25,'grey',3,2,vert=True)
    n1=len(P); box(0,0,0,304,200,5,'alu',7,3,vert=True); box(0,0,4.9,296,192,.3,'screen',4,2,vert=True); box(-112,0,5.2,56,176,.2,'uidim'); cyl(38,22,5.2,40,.2,'uidim',n=48); cyl(38,22,5.35,26,.2,'ui',n=48); box(38,-62,5.2,170,18,.2,'uidim',4,2,vert=True)
    for i in range(5): box(-112,64-i*22,5.4,40,9,.2,'ui' if i==0 else 'screen')
    M=Matrix.Translation((0,106,6))@Matrix.Rotation(math.radians(108-180+180),4,'X')@Matrix.Translation((0,100,0))
    bpy.context.view_layer.update()
    # ecran : bas a la charniere, face vers -Y
    M=Matrix.Translation((0,104,7))@Matrix.Rotation(math.radians(75),4,'X')@Matrix.Translation((0,100,-2))
    for o in P[n1:]: o.matrix_world=M@o.matrix_world
    bpy.context.view_layer.update(); T=Matrix.Translation((dx,dy,0))@Matrix.Scale(k,4)
    for o in P[n0:]: o.matrix_world=T@o.matrix_world
def laptop(): _lap()
def devices():
    _lap(0,40); n=len(P); smartphone(); bpy.context.view_layer.update()
    for o in P[n:]: o.matrix_world=Matrix.Translation((205,-40,0))@Matrix.Rotation(math.radians(-10),4,'Z')@o.matrix_world
def monitor():
    box(0,0,0,180,130,6,'plastic',8,3,vert=True); box(0,25,6,40,14,90,'plastic',3); box(0,12,70,460,16,275,'plastic',4); box(0,3.8,76,448,.8,263,'screen'); box(-170,3.2,84,80,.6,247,'uidim'); cyl(50,3.2,225,62,.6,'uidim','y',56); cyl(50,2.7,225,40,.6,'ui','y',56); box(50,3.2,100,260,.6,30,'uidim')
def desktop_pc():
    box(0,0,6,95,190,205,'plastic',4,3); box(0,-95.2,14,84,1,188,'chip'); 
    for z in(62,150): cyl(0,-95.8,z,36,.8,'dark','y',48); [tor(0,-96.4,z,r,.7,'grey',(math.pi/2,0,0)) for r in(10,19,28,36)]
    cyl(34,-70,211,4,1.5,'steel',n=24); [box(10-i*12,-72,210.9,7,12,.4,'dark') for i in range(3)]
    for x in(-38,38):
        for y in(-80,80): cyl(x,y,0,6,7,'dark',n=20)
def server():
    box(0,0,0,170,200,165,'plastic',5,3); 
    for i in range(4): x=(i-1.5)*37; box(x,-100.4,34,33,1.4,120,'chip',.5); box(x,-101.4,40,22,1.4,5,'grey',.5); [box(x,-101.2,56+k*9,24,.5,3,'dark') for k in range(9)]; cyl(x+11,-101.3,146,1.6,.8,'green','y',16)
    box(0,-100.4,8,150,1.2,18,'dark',.5); cyl(-62,-101.5,17,5,1.5,'steel','y',28); [box(-30+i*12,-101.2,16,5,.6,2,'green' if i<3 else 'orange') for i in range(4)]
def antenna():
    cyl(0,0,0,16,6,'plastic'); cyl(0,0,6,5,10,'gold',n=6); cyl(0,0,16,5.2,95,'plastic',r2=4); sph(0,0,111,4,'plastic')
def cloud():
    for x,z,r in((-38,24,24),(-8,40,34),(30,30,28),(54,20,20),(-58,16,16)): sph(x,0,z,r,'white',(1,.62,1),n=32)
    box(-2,0,0,112,28,24,'white',11,4)
def lock_shape(z,k=1):
    box(0,-9,z,34*k,10,26*k,'gold',3,3); tor(0,-9,z+26*k,11*k,2.7*k,'steel',(math.pi/2,0,0)); cyl(0,-14.3,z+15*k,3.6*k,1,'dark','y',24); box(0,-14.3,z+5*k,2.8*k,1,10*k,'dark')
def shield():
    import bmesh; b=bmesh.new(); half=[(0,92),(12,86),(38,80),(38,46),(33,28),(20,12),(0,0)]; pts=half+[(-x,y) for x,y in half[-2:0:-1]]
    def slab(s,y0,y1,m):
        bb=bmesh.new(); f=[bb.verts.new((x*s,y0,46+(z-46)*s)) for x,z in pts]; g=[bb.verts.new((x*s,y1,46+(z-46)*s)) for x,z in pts]; bb.faces.new(f); bb.faces.new(g[::-1]); n=len(pts)
        for i in range(n): bb.faces.new((f[i],g[i],g[(i+1)%n],f[(i+1)%n]))
        bmesh.ops.recalc_face_normals(bb,faces=bb.faces); bmesh.ops.bevel(bb,geom=[e for e in bb.edges if abs(e.verts[0].co.y-e.verts[1].co.y)<1e-6],offset=1.2,segments=2,affect='EDGES')
        me=bpy.data.meshes.new('s'); bb.to_mesh(me); o=bpy.data.objects.new('s',me); bpy.context.scene.collection.objects.link(o); fin(o,m)
    slab(1,-5,7,'alu'); slab(.86,-7,-2,'blue'); lock_shape(27)
def database():
    for i in range(3): cyl(0,0,i*24,36,20,'alu',n=56); cyl(0,0,i*24+20,33,4,'plastic',n=56); sph(27,-24.4,i*24+10,2,'green',n=12)
def globe():
    cyl(0,0,0,26,4,'plastic',n=48); cyl(0,0,4,3,10,'steel'); sph(0,0,54,40,'blue',n=40)
    for a in range(3): tor(0,0,54,40.2,.7,'white',(math.pi/2,0,a*math.pi/3),n=64)
    for z in(-22,0,22): tor(0,0,54+z,math.sqrt(40**2-z*z)+.2,.7,'white',n=64)
def solar_panel():
    box(0,0,0,170,110,4,'alu',1.5); box(0,0,3.9,162,102,.4,'solar'); [box((i-2.5)*27,0,4.25,.6,102,.15,'lightgrey') for i in range(1,6)]; [box(0,(i-1)*25.5-12.75+12.75*0,4.25,162,.5,.15,'lightgrey') for i in range(0,3)]
def light_bulb():
    cyl(0,0,0,5,3,'dark',n=24,r2=8); cyl(0,0,3,13,20,'steel'); [tor(0,0,5+i*4,13,1.1,'steel') for i in range(5)]; cyl(0,0,23,14,22,'white',r2=26); sph(0,0,58,30,'warm',n=36)
def relay_module():
    pcb(50,26,'pcbblue',.8,1.6,[(-22.5,10.5,1.4),(22.5,10.5,1.4),(-22.5,-10.5,1.4),(22.5,-10.5,1.4)]); imp('relay',2,0,-1.9,90); box(19,0,1.6,8,15.5,10,'blue',.4); [cyl(19,(i-1)*5,11.5,1.8,.2,'steel',n=20) for i in range(3)]; [box(23,(i-1)*5,3,.4,3.6,4,'dark') for i in range(3)]; pinrow(3,-21.5,0,1.6,'y'); ic(-14,-4,1.6,6,4.5,2.6); box(-14,8,1.6,1.8,1,.8,'red'); box(-10.5,8,1.6,1.8,1,.8,'green'); [pt(r,-21.5,(i-1)*2.54,8,'+z') for i,r in enumerate(('vcc|5 ?v','gnd|masse','(^| )in|signal|gpio'))]; [pt(r,24,(i-1)*5,5,'+x') for i,r in enumerate(('nc','com','no'))]; txt('1 RELAY',-14,-10.5,1.66,2)
def smart_plug():
    cyl(0,0,0,27,40,'white',n=56); cyl(0,0,39.9,22,.3,'lightgrey',n=48); cyl(0,0,40.1,20,.2,'white',n=48); [cyl(x,0,40.2,2.6,.2,'dark',n=20) for x in(-9.5,9.5)]; cyl(0,11,40,2.3,9,'steel',n=20); [cyl(x,0,-18,2.3,18,'steel',n=20) for x in(-9.5,9.5)]; box(0,-27,20,8,1.4,8,'green',.6)
def tft_screen():
    pcb(108,66,'pcbblack',2,1.6,[(-51,30,1.5),(51,30,1.5),(-51,-30,1.5),(51,-30,1.5)]); box(0,1,1.6,98,60,4,'plastic',.6); box(2,1,5.55,90,54,.2,'screen'); cyl(-14,6,5.75,14,.1,'uidim',n=40); cyl(-14,6,5.8,9,.1,'ui',n=40); [box(26,18-i*11,5.75,30,5,.1,'uidim') for i in range(4)]
def display_7seg():
    box(0,0,0,50,19,8,'chip',.4)
    def seg(x,on): 
        w,h=6,5.6
        for i,(dx,dy,sx,sy) in enumerate(((0,h,w,1.2),(w/2+.3,h/2,1.2,h-.8),(w/2+.3,-h/2,1.2,h-.8),(0,-h,w,1.2),(-w/2-.3,-h/2,1.2,h-.8),(-w/2-.3,h/2,1.2,h-.8),(0,0,w,1.2))): box(x+dx,dy,7.95,sx,sy,.12,'red' if on[i]=='1' else 'plastic')
    for x,s in zip((-18,-6.5,6.5,18),('0110000','1101101','1111001','0110011')): seg(x,s)
    [cyl(0,y,7.95,.7,.12,'red',n=12) for y in(-2.5,2.5)]; [box((i-2.5)*2.54,y,-5,.5,.5,5,'steel') for i in range(6) for y in(-7.6,7.6)]
def resistor():
    cyl(0,0,4,.32,13,'steel','x',12); cyl(0,0,4,1.35,5.2,'tan','x',28)
    for x in(-2.4,2.4): sph(x,0,4,1.6,'tan',(.8,1,1),20)
    for x,c in((-1.9,'orange'),(-.8,'orange'),(.3,'copper'),(1.9,'gold')): cyl(x,0,4,1.62 if abs(x)>1.5 else 1.4,.55,c,'x',28)
    for s in(-1,1): cyl(s*6.4,0,0,.32,4.1,'steel',n=12); sph(s*6.4,0,4,.34,'steel',n=10); pt('entree|gauche|1' if s<0 else 'sortie|droite|2',s*6.4,0,.4,'-x' if s<0 else '+x')
def led():
    cyl(0,0,9,2.9,1,'tint',n=36); cyl(0,0,10,2.5,4.6,'tint',n=36); sph(0,0,14.6,2.5,'tint',n=32)
    box(-1.27,0,0,.5,.5,9.2,'steel'); box(1.27,0,1.5,.5,.5,7.7,'steel'); pt('anode|\\+|positi',1.27,0,1.7,'+x'); pt('cathode|-|gnd|masse|negati',-1.27,0,.3,'-x')
def mk(n,rz=0,flip=0,ports=()):
    def f():
        imp(n,0,0,0,rz,flip)
        for a in ports: pt(*a)
    globals()[n]=f; f.__name__=n
UN=lambda m,top:((m*.0254-34.3+1.25),(24 if top else -24),11.5)
UNO=[(f'(gpio|d|pin|broche|~) ?~?{i}(?!\\d)',*UN(2500-100*i if i<8 else 1640-100*(i-8),1),'+z') for i in range(14)]+[(f'a{i}',*UN(2000+100*i,0),'+z') for i in range(6)]+[('3[.,v]3',*UN(1400,0),'+z'),('5 ?v|vcc',*UN(1500,0),'+z'),('gnd|masse',*UN(1600,0),'+z'),('vin',*UN(1800,0),'+z'),('sda',*UN(2400,0),'+z'),('scl',*UN(2500,0),'+z'),('usb|alim',-36,10,6,'-x')]
def row(names,y,z,dx=2.54,d='-y',x0=0): return [(r,x0+(i-(len(names)-1)/2)*dx,y,z,d) for i,r in enumerate(names)]
mk('arduino_uno',ports=UNO); mk('esp8266'); mk('bme280',ports=row(['vcc|vin|3 ?v|5 ?v','3vo','gnd|masse','scl|sck','sdo','sda|sdi','cs'],-8.2,2));
mk('buzzer',ports=[('\\+|gpio|signal|positi',3.8,0,.5,'+x'),('-|gnd|masse|negati',-3.8,0,.5,'-x')]); mk('capacitor',ports=[('\\+|positi',-1.75,0,.3,'-x'),('-|gnd|negati',1.75,0,.3,'+x')]); mk('ceramic_cap'); mk('coin_cell'); mk('dc_motor'); mk('diode',ports=[('cathode|-|gnd',-5.1,0,.3,'-x'),('anode|\\+',5.1,0,.3,'+x')])
mk('dht11',90,ports=row(['vcc|3 ?v|5 ?v|\\+','data|out|signal|gpio','nc','gnd|masse|-'],0,1)); mk('dip8'); mk('dip16'); mk('gear_motor'); mk('lcd1602',ports=[('.',-30,17,6,'+y')]); mk('microphone'); mk('mosfet',ports=row(['gate|gpio|signal','drain|charge','source|gnd'],0,.5));
mk('potentiometer',ports=row(['1|gnd|masse','2|curseur|signal|a0','3|vcc|3 ?v|5 ?v'],-12,2,5)); mk('servo',ports=[('.',15,0,4,'+x')]); mk('servo_driver'); mk('speaker'); mk('switch'); mk('transistor',ports=row(['collecteur|c$','base|gpio|signal','emetteur|gnd|e$'],0,.5,1.27))
def button():
    box(0,0,2.6,12,12,3.4,'plastic',.4); box(0,0,5.95,11.6,11.6,.5,'steel',.3); cyl(0,0,6.4,3.6,1,'dark'); cyl(0,0,7.2,5.2,4,'red'); 
    for x in(-4.6,4.6):
        for y in(-4.6,4.6): cyl(x,y,6.4,.6,.25,'dark',n=14)
    for x in(-1,1):
        for y in(-2.5,2.5): box(x*6.3,y,0,.3,1,4,'steel')
    pt('1|gpio|signal|entree',-6.4,-2.5,.6,'-x'); pt('2|gnd|masse|sortie',6.4,-2.5,.6,'+x')
def oled():
    pcb(27.3,27.8,'pcbblue',.8,1.4,[(-11.6,11.8,1.1),(11.6,11.8,1.1),(-11.6,-11.8,1.1),(11.6,-11.8,1.1)]); box(0,-.5,1.4,26.7,19.3,1.5,'glass',.2); box(0,-9.2,2.88,26,1.6,.06,'grey')
    txt('12:45',-4,3,2.95,5.4,'ui'); txt('21,4 C',-5,-3,2.95,3.2,'white'); [box(6+i*1.8,-4.6,2.9,1.1,1.5+i*1.3,.08,'ui') for i in range(4)]
    pinrow(4,0,11.8,1.4); [pt(r,(i-1.5)*2.54,11.8,9.9,'+z') for i,r in enumerate(('gnd|masse','vcc|3 ?v|5 ?v','scl|sck','sda'))]
def led_matrix():
    box(0,0,0,32,32,6.5,'chip',.3); on=('00111100','01000010','10100101','10000001','10100101','10011001','01000010','00111100')
    for r in range(8):
        for c in range(8): cyl((c-3.5)*4,(3.5-r)*4,6.48,1.5,.12,'red' if on[r][c]=='1' else 'grey',n=16)
    for i in range(8): [box((i-3.5)*2.54,y,-4,.5,.5,4,'steel') for y in(-12,12)]
ALL=[k for k,v in list(globals().items()) if callable(v) and getattr(v,'__code__',None) and v.__code__.co_argcount==0 and k not in('act','ALL','f')]
def thumb(n,v,sz):
    s=bpy.context.scene; s.render.engine='CYCLES'; s.cycles.samples=24; s.cycles.use_denoising=True; s.render.film_transparent=True; s.render.resolution_x=s.render.resolution_y=360; s.view_settings.view_transform='Standard'
    w=bpy.data.worlds.new('w'); s.world=w; w.use_nodes=True; b=next(x for x in w.node_tree.nodes if x.type=='BACKGROUND'); b.inputs[0].default_value=(.8,.87,1,1); b.inputs[1].default_value=.75
    R=Matrix.Rotation(math.radians(-14),3,'Z')@Matrix.Rotation(math.radians(48),3,'X'); cam=bpy.data.cameras.new('c'); cam.type='ORTHO'; cam.clip_end=1e5; o=bpy.data.objects.new('c',cam); s.collection.objects.link(o); s.camera=o
    q=[R.transposed()@p for p in v]; lo=[min(p[k] for p in q) for k in range(3)]; hi=[max(p[k] for p in q) for k in range(3)]; cam.ortho_scale=max(hi[0]-lo[0],hi[1]-lo[1])*1.04
    o.matrix_world=Matrix.Translation(R@Vector(((lo[0]+hi[0])/2,(lo[1]+hi[1])/2,hi[2]+100)))@R.to_4x4()
    for rot,e,a in(((.7,.3,.4),3.2,.25),((.9,-.6,-.9),1.1,.6)): l=bpy.data.lights.new('l','SUN'); l.energy=e; l.angle=a; lo_=bpy.data.objects.new('l',l); lo_.rotation_euler=rot; s.collection.objects.link(lo_)
    s.render.image_settings.file_format='PNG'; s.render.image_settings.color_mode='RGBA'; s.render.filepath=f'{OUT}/{n}.png'; bpy.ops.render.render(write_still=True)
def export(n):
    bpy.ops.wm.read_factory_settings(use_empty=True); P.clear(); PORTS.clear(); globals()[n](); bpy.context.view_layer.update()
    bpy.ops.object.select_all(action='DESELECT')
    for o in P:
        o.select_set(True); M=o.matrix_world.copy(); o.parent=None; o.matrix_world=M
    bpy.context.view_layer.objects.active=P[0]; bpy.ops.object.join(); o=bpy.context.object; o.name=n; bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
    v=[x.co for x in o.data.vertices]; c=[(min(p[k] for p in v)+max(p[k] for p in v))/2 for k in(0,1)]; z=min(p.z for p in v); o.data.transform(Matrix.Translation((-c[0],-c[1],-z)))
    import json; d={'x':(1,0,0),'y':(0,1,0),'z':(0,0,1)}; g=lambda q:[round(q[0],2),round(q[2],2),round(-q[1],2)]
    sz=[max(p[k] for p in v)-min(p[k] for p in v) for k in range(3)]
    ports=[{'m':rx,'p':g((p[0]-c[0],p[1]-c[1],p[2]-z)),'d':g([(1 if q[0]=='+' else -1)*t for t in d[q[1]]])} for rx,p,q in PORTS]
    json.dump({'size':[round(sz[0],1),round(sz[2],1),round(sz[1],1)],'ports':ports},open(f'{OUT}/{n}.json','w'))
    if os.environ.get('THUMB'): thumb(n,v,sz)
    bpy.ops.export_scene.gltf(filepath=f'{OUT}/{n}.glb',export_format='GLB',use_selection=True,export_yup=True,export_apply=True,export_texcoords=False,export_animations=False)
if __name__=='__main__':
    want=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
    for n in want or ALL:
        try: export(n); print('OK',n)
        except Exception as e:
            import traceback; traceback.print_exc(); print('KO',n,e)

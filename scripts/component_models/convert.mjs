import fs from 'fs'; import occtInit from 'occt-import-js';
import {Document,NodeIO} from '@gltf-transform/core'; import {KHRMeshQuantization} from '@gltf-transform/extensions';
import {weld,simplify,quantize,dedup,prune,flatten,join} from '@gltf-transform/functions'; import {MeshoptSimplifier} from 'meshoptimizer';
const [,,name,maxTris='14000']=process.argv; const MAX=+maxTris;
const occt=await occtInit();
const r=occt.ReadStepFile(new Uint8Array(fs.readFileSync(`work/step/${name}.step`)),{linearUnit:'millimeter',linearDeflectionType:'bounding_box_ratio',linearDeflection:0.0012,angularDeflection:0.45});
if(!r.success){console.log('FAIL',name);process.exit(1)}
const groups=new Map(); let lo=[1e9,1e9,1e9],hi=[-1e9,-1e9,-1e9],tris=0;
for(const m of r.meshes){const P=m.attributes.position.array,N=m.attributes.normal?.array,I=m.index.array;
 const base=m.color||[.6,.6,.6]; const nT=I.length/3; const col=new Array(nT).fill(base);
 for(const f of m.brep_faces||[]) if(f.color) for(let t=f.first;t<=f.last;t++) col[t]=f.color;
 for(let t=0;t<nT;t++){const k=col[t].map(v=>Math.round(v*24)/24).join(); if(!groups.has(k))groups.set(k,{p:[],n:[],c:col[t]}); const g=groups.get(k); tris++;
  for(let j=0;j<3;j++){const i=I[t*3+j]; const v=[P[i*3],P[i*3+2],-P[i*3+1]]; for(let a=0;a<3;a++){lo[a]=Math.min(lo[a],v[a]);hi[a]=Math.max(hi[a],v[a])} g.p.push(...v); g.n.push(N?N[i*3]:0,N?N[i*3+2]:1,N?-N[i*3+1]:0)}}}
const c=[(lo[0]+hi[0])/2,lo[1],(lo[2]+hi[2])/2];
const d=new Document(); const buf=d.createBuffer(); const mesh=d.createMesh(name);
for(const g of groups.values()){for(let i=0;i<g.p.length;i++)g.p[i]-=c[i%3];
 const [R,G,B]=g.c; const mx=Math.max(R,G,B),mn=Math.min(R,G,B); const metal=mx-mn<.09&&mx>.55&&mx<.93||(R>.6&&G>.45&&B<.55&&R-B>.2&&R-B<.6);
 const lin=v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4;
 const mat=d.createMaterial(name).setBaseColorFactor([lin(R),lin(G),lin(B),1]).setMetallicFactor(metal?.75:.05).setRoughnessFactor(metal?.32:.55);
 mesh.addPrimitive(d.createPrimitive().setMaterial(mat).setAttribute('POSITION',d.createAccessor().setType('VEC3').setArray(new Float32Array(g.p)).setBuffer(buf)).setAttribute('NORMAL',d.createAccessor().setType('VEC3').setArray(new Float32Array(g.n)).setBuffer(buf)))}
d.createScene().addChild(d.createNode(name).setMesh(mesh));
await MeshoptSimplifier.ready; const tr=[weld()]; if(tris>MAX) tr.push(simplify({simplifier:MeshoptSimplifier,ratio:MAX/tris,error:.004}));
await d.transform(...tr,prune(),dedup(),quantize({quantizePosition:14,quantizeNormal:8}));
const out=await new NodeIO().registerExtensions([KHRMeshQuantization]).writeBinary(d); fs.writeFileSync(`work/glb/${name}.glb`,out);
let ft=0; for(const p of mesh.listPrimitives()) ft+=(p.getIndices()?.getCount()??0)/3;
console.log(name.padEnd(16),hi.map((h,a)=>(h-lo[a]).toFixed(1)).join('x').padEnd(20),'tris',tris,'->',ft,'mats',groups.size,(out.length/1024|0)+'K');

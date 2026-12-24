import fs from 'fs'; import sharp from 'sharp'; import {NodeIO} from '@gltf-transform/core'; import {KHRMeshQuantization} from '@gltf-transform/extensions';
import {weld,quantize,dedup,prune,joinPrimitives} from '@gltf-transform/functions'; import {Logger,Verbosity} from '@gltf-transform/core';
const [,,src,out,json]=process.argv; fs.mkdirSync(out,{recursive:true}); const cat={}; const io=new NodeIO().registerExtensions([KHRMeshQuantization]).setLogger(new Logger(Verbosity.ERROR));
const names=fs.readdirSync(src).filter(f=>f.endsWith('.glb')).map(f=>f.slice(0,-4)).sort();
for(const n of names){const d=await io.read(`${src}/${n}.glb`); d.setLogger(new Logger(Verbosity.ERROR));
 // fusionne les materiaux importes identiques en un seul maillage par couleur
 for(const m of d.getRoot().listMaterials()) if(!m.getName().startsWith('tint')) m.setName('');
 await d.transform(dedup());
 for(const m of d.getRoot().listMeshes()){const by=new Map(); for(const p of m.listPrimitives()){const k=p.getMaterial(); (by.get(k)??by.set(k,[]).get(k)).push(p)} for(const g of by.values()) if(g.length>1){const j=joinPrimitives(g); g.forEach(p=>{m.removePrimitive(p)}); m.addPrimitive(j)}}
 await d.transform(weld(),prune(),dedup(),quantize({quantizePosition:14,quantizeNormal:8})); fs.writeFileSync(`${out}/${n}.glb`,await io.writeBinary(d));
 await sharp(`${src}/${n}.png`).png({palette:true,colours:128,effort:9}).toFile(`${out}/${n}.png`); cat[n]=JSON.parse(fs.readFileSync(`${src}/${n}.json`))}
fs.writeFileSync(json,'{\n'+names.map(n=>` ${JSON.stringify(n)}: ${JSON.stringify(cat[n])}`).join(',\n')+'\n}\n');
const S=180,C=10; const cells=await Promise.all(names.map(async(n,i)=>({input:await sharp(`${out}/${n}.png`).resize(S-14,S-14).extend({top:7,bottom:7,left:7,right:7,background:{r:0,g:0,b:0,alpha:0}}).toBuffer(),left:(i%C)*S,top:Math.floor(i/C)*S})));
await sharp({create:{width:C*S,height:Math.ceil(names.length/C)*S,channels:3,background:'#1b1d20'}}).composite(cells).png().toFile('../thumbs.png'); console.log(names.join(' '));

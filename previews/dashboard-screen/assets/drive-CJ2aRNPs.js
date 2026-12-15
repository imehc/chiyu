import{A as e,Ht as t,It as n,L as r,Lt as i,M as a,Mt as o,Nt as s,O as c,P as l,Pt as u,Rt as d,S as f,Ut as p,X as m,Y as h,Yt as g,dt as _,f as v,l as y,ot as b,r as x,rn as S,st as C,w,x as T,xt as E,yt as D}from"./three.module-CAMOgzBD.js";import{r as O,t as k}from"./GLTFLoader-CKKXGZxO.js";import{n as A}from"./road-B74Q3ng3.js";var j=new URL(`draco_decoder-Z1_iN-Ht.wasm`,import.meta.url).href,M=new URL(`draco_wasm_wrapper-fZCQGLGb.js`,import.meta.url).href;function N(e){return()=>(e=Math.imul(e,1664525)+1013904223>>>0,e/4294967296)}function P(){let e=N(72),t=Uint8Array.from({length:65536},()=>e()*256),n=new T(t,256,256,o);return n.wrapS=n.wrapT=s,n.magFilter=h,n.minFilter=m,n.generateMipmaps=!0,n.needsUpdate=!0,n}var F={terrain:`
		float m = noiseAt(p * 0.047) + 0.5 * noiseAt(p * 0.19);
		float f = noiseAt(p * 0.62) + 0.72 * noiseAt(p * 2.2) + 0.58 * noiseAt(p * 9.);
		vec3 moss = mix(vec3(.024,.051,.022), vec3(.159,.182,.062), smoothstep(-.32,.55,m));
		diffuseColor.rgb = mix(moss, diffuseColor.rgb, .14) * (.85 + m * .33 + f * .72);`,asphalt:`
		float gravel = noiseAt(p * 128.) + .55 * noiseAt(p * 43.);
		float wear = noiseAt(p * .26) * .11 + noiseAt(p * 2.5) * .085;
		float across = abs(vMapUv.x);
		float track = smoothstep(.14,.55, abs(abs(across - 1.85) - .81));
		float shoulder = smoothstep(2.9,4.1,across);
		float nearDetail = 1. - smoothstep(3., 22., distance(cameraPosition, vGround));
		diffuseColor.rgb = mix(vec3(.103,.108,.115), diffuseColor.rgb, .24 * nearDetail);
		diffuseColor.rgb *= .86 + .105 * track + wear + .64 * gravel;
		diffuseColor.rgb *= mix(vec3(1.),vec3(.78,.74,.68),shoulder);`,tunnel:`
		float station = dot(vGround - portalOrigin, lampAxis);
		float lamp = pow(.5 + .5 * cos(6.283185 * station), 8.);
		lamp *= 1. - smoothstep(55., 220., distance(cameraPosition,vGround));
		float crown = 1. - smoothstep(.02,.44,abs(vMapUv.x - .5));
		float mottling = noiseAt(vec2(p.x + p.y, vGround.y) * 16.);
		float side = min(vMapUv.x, 1. - vMapUv.x);
		float paint = 1. - smoothstep(.001,.0025,abs(side - .047));
		diffuseColor.rgb = mix(diffuseColor.rgb, vec3(.085,.195,.18), paint);
		diffuseColor.rgb *= vec3(.62,.66,.72) + lamp * (.12 + crown * .76) + mottling * .13;`,"tunnel-asphalt":`
		float station = dot(vGround - portalOrigin, lampAxis);
		float pool = .5 + .5 * cos(6.283185 * station);
		pool *= 1. - smoothstep(55., 220., distance(cameraPosition,vGround));
		float daylight = 1. - smoothstep(0., .24, station);
		diffuseColor.rgb *= vec3(.68,.73,.81) + pool * .20 + daylight * .72 + noiseAt(p * 98.) * .46;`,portal:`
		vec3 offset = vGround - portalOrigin;
		float x = abs(dot(offset.xz, normalize(vec2(lampAxis.z, -lampAxis.x))));
		float y = offset.y;
		float depth = length(vec2(x, max(0., y - 2.)));
		float concrete = noiseAt(vec2(x * 12., y * 4.))*.18 + noiseAt(vec2(x,y)*90.)*.26;
		diffuseColor.rgb *= .88 + concrete + smoothstep(0., 1.6, y) * .14;
		if (depth > 5.31 || depth < 4.76) diffuseColor.rgb *= .62;
		if (y < 2.35 && x > 4.79 && x < 5.29) {
			float stripe = smoothstep(-.03,.03, sin((y - x) * 10.));
			diffuseColor.rgb = mix(vec3(.022), vec3(.95,.58,.04), stripe) * (1. + concrete);
		}`};function I(e,t,n){e.customProgramCacheKey=()=>e.name,e.onBeforeCompile=r=>{r.uniforms.grain={value:t},r.uniforms.portalOrigin={value:n?.origin??new S},r.uniforms.lampAxis={value:n?.axis??new S},r.vertexShader=`varying vec3 vGround;\n${r.vertexShader}`.replace(`#include <begin_vertex>`,`#include <begin_vertex>
vGround = (modelMatrix * vec4(position,1.)).xyz;`),r.fragmentShader=`varying vec3 vGround;
		uniform sampler2D grain;
		uniform vec3 portalOrigin, lampAxis;
		float noiseAt(vec2 uv) { return texture2D(grain, uv / 256.).r - 0.5; }
		${r.fragmentShader}`.replace(`#include <map_fragment>`,`
			#include <map_fragment>
			vec2 p = vGround.xz;
			${F[e.name]}
		`)}}function L(t,n){if(t.length<17)return;let r=t[0],i=t[t.length-1],a=new S(i.x-r.x,i.z-r.z,r.y-i.y),o=a.length(),s=new e;s.rotation.y=Math.atan2(-a.x,-a.z),s.position.set(r.x,r.z-.15,-r.y),s.translateX(-1.5);let c={origin:s.position,axis:a.clone().normalize().divideScalar(t[16].distance-r.distance)},l=new d;l.moveTo(-5.46,-1),l.lineTo(-5.46,2),l.absarc(0,2,5.46,Math.PI,0,!0),l.lineTo(5.46,-1),l.lineTo(4.64,-1),l.lineTo(4.64,2),l.absarc(0,2,4.64,0,Math.PI,!1),l.lineTo(-4.64,-1),l.closePath();let u=new _({color:12368302,roughness:.93});u.name=`portal`,I(u,n,c);let f=new b(new w(l,{depth:1.5,bevelSize:.045,bevelThickness:.045,bevelSegments:2}),u);f.position.z=-.5,f.castShadow=f.receiveShadow=!0,s.add(f);let p=new y(1.2,.38,o),m=new C({color:6908258});for(let e of[-1,1]){let t=new b(p,m);t.position.set(e*4.15,a.y/2-.05,-Math.hypot(a.x,a.z)/2),t.rotation.x=Math.asin(a.y/o),s.add(t)}return{group:s,lighting:c}}function R(e){return new b(new p(5600,40,20),new i({side:1,depthWrite:!1,uniforms:{grain:{value:e}},vertexShader:`varying vec3 ray;
		void main(){ray = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);}`,fragmentShader:`varying vec3 ray;
		uniform sampler2D grain;
		float n(vec2 p){ return texture2D(grain, p / 256.).r; }
		void main(){
			vec3 dir = normalize(ray);
			float h = max(dir.y,0.);
			float sun = pow(max(0.,dot(dir,normalize(vec3(-.55,.78,-.42)))), 5.);
			vec3 horizon = vec3(.68,.77,.82);
			vec3 sky = mix(horizon, vec3(.105,.31,.61), 1.-exp(-h*3.4)) + sun * vec3(.28,.21,.14);
			vec2 p = dir.xz * 4.6 / (h + .065);
			float cloud = n(p)*.46+n(p*2.21)*.26+n(p*5.1)*.15+n(p*11.)*.08+n(p*25.)*.05;
			sky = mix(sky, vec3(.94,.94,.91), smoothstep(.47,.76,cloud)*smoothstep(.01,.27,h)*.82);
			float ridge = n(dir.xz*7.)*.07+n(dir.xz*23.)*.018+n(dir.xz*86.)*.008;
			sky = mix(vec3(.43,.56,.63),sky,smoothstep(ridge-.026,ridge-.023,dir.y));
			gl_FragColor = vec4(sky,1.);
			#include <colorspace_fragment>
		}`}))}function z(e){let t=N(e),n=document.createElement(`canvas`);n.width=n.height=512;let r=n.getContext(`2d`);if(!r)throw Error(`无法创建植被纹理`);if(e===0){for(let e=0;e<480;e++){let e=28+t()*456,n=(e-256)*.29+(t()-.5)*146,i=(55+t()**2*398)*(1-Math.abs(e-256)/328);r.fillStyle=`hsl(${55+t()*35},${24+t()*17}%,${14+t()*22+i*.035}%)`,r.beginPath(),r.moveTo(e-3,512),r.quadraticCurveTo(e,512-i*.76,e+n,512-i),r.quadraticCurveTo(e+7,512-i*.76,e+4,512),r.fill()}r.globalCompositeOperation=`source-atop`;let e=r.createLinearGradient(0,230,0,512);e.addColorStop(0,`#141b0d00`),e.addColorStop(1,`#141b0daa`),r.fillStyle=e,r.fillRect(0,0,512,512)}else{let n=e===2;r.fillStyle=`#3e3023`,r.fillRect(251,82,10,430);let i=Array.from({length:42},(e,t)=>`hsl(${n?103:87},${21+t/4}%,${10+t}%)`),a=Array.from({length:166},(e,i)=>{let a=1-i/166,o=n?a*190:Math.sqrt(1-(2*a-1)**2)*197,s=256+(t()-.5)*o*2,c=49+a*372+(t()-.5)*47,l=14+t()*40;return r.strokeStyle=`#393126`,r.lineWidth=1.4,r.beginPath(),r.moveTo(256,c+46),r.quadraticCurveTo(256+(s-256)*.4,c+40*t(),s,c),r.stroke(),{x:s,y:c,radius:l,t:a}});for(let{x:e,y:n,radius:o,t:s}of a){let a=(1-s)*14+t()*11;for(let s=0;s<185;s++){let s=t()*Math.PI*2,c=t()**.72*o,l=Math.sin(s)*c,u=a+t()*13-l*.25;r.fillStyle=i[Math.max(0,Math.min(41,Math.floor(u)))],r.fillRect(e+Math.cos(s)*c,n+l*.73,2+t()*6,1+t()*5)}}}let i=new v(n);return i.colorSpace=u,i}async function B(n,i,a){let o=[],s=[];n.traverse(e=>{if(!(e instanceof b))return;let t=e.material.name;if(t!==`terrain`&&t!==`asphalt`&&t!==`tunnel-asphalt`)return;let{attributes:n,index:r}=e.geometry;(t===`terrain`?o:s).push({positions:n.position.array,indices:r.array})});let c=new Worker(new URL(new URL(`woodlands.worker-Dhgy0R6d.js`,import.meta.url).href,``+import.meta.url),{type:`module`}),u,d=new Promise((e,t)=>{u=()=>t(i.reason),i.addEventListener(`abort`,u,{once:!0}),c.onmessage=({data:t})=>e(t),c.onerror=e=>t(Error(e.message)),c.postMessage({ground:o,roads:s})});async function f(){let e=[];for(let t of[0,1,2]){await new Promise(e=>setTimeout(e,0)),i.throwIfAborted();let n=z(t);a(n),e.push(new C({map:n,alphaTest:.32,side:2,alphaToCoverage:!0}))}return e}let[p,m]=await Promise.all([d,f()]).finally(()=>{i.removeEventListener(`abort`,u),c.terminate()}),h=new e,g=new E(1,1).translate(0,.47,0);for(let{species:e,matrices:n,colors:i,center:a,radius:o}of p){let s=new r(g,m[e],n.length/16);s.instanceMatrix.array.set(n),s.instanceColor=new l(i,3),s.boundingSphere=new t(new S().fromArray(a),o),s.castShadow=e!==0,h.add(s)}return h}async function V(e,t,i,o,s){let l=new n,u=new D(48,1,.55,6500),d=new x({antialias:!0,powerPreference:`high-performance`}),p=d.domElement;p.className=`road-drive`,p.setAttribute(`aria-hidden`,`true`);let m=new O().setDecoderPath({js:M,wasm:j}).setWorkerLimit(3),h=new k().setDRACOLoader(m),v=new Map,y=P(),S=new Set([y]),w=R(y);l.add(w);let T=L(o.flatMap(e=>e.points.filter(e=>e.kind===`tunnel`)),y);T&&l.add(T.group);let E=new f(16773595,2.85);l.add(new a(14741503,11906700,1.53),E,E.target),l.fog=new c(12834013,83e-5),d.shadowMap.enabled=!0,d.shadowMap.type=1,E.castShadow=!0,E.shadow.mapSize.set(2048,2048),Object.assign(E.shadow.camera,{left:-52,right:52,bottom:-52,top:52,near:5,far:240}),E.shadow.camera.updateProjectionMatrix(),E.shadow.normalBias=.035,E.shadow.bias=-12e-5,E.shadow.autoUpdate=!1,h.register(e=>({name:`road-shared-materials`,loadMaterial(t){let n=e.json.materials[t].name,r=v.get(n);if(r)return r;let i=e.loadMaterial(t).then(e=>{for(let t of Object.values(e))t instanceof g&&S.add(t);return e instanceof _&&(e.map&&(e.map.anisotropy=8),n===`asphalt`&&e.normalScale.multiplyScalar(.32),n===`steel`&&(e.metalness=.32,e.roughness=.65,e.color.setHex(14412287)),n===`rock`&&e.color.setHex(11511437)),e instanceof C&&e.map&&(e.map.anisotropy=8),e});return v.set(n,i),i}}));async function N(e){let n=new URL(e,t),r=await fetch(n,{signal:s});if(!r.ok)throw Error(`无法加载驾驶路段 ${n.pathname}`);let i=(await h.parseAsync(await r.arrayBuffer(),new URL(`.`,n).href)).scene;return i.traverse(e=>{if(!(e instanceof b))return;let t=e.material.name;if(t===`asphalt`){let{uv:t}=e.geometry.attributes,n=0;for(let e=0;e<t.count;e++)n=Math.max(n,Math.abs(t.getX(e)));let r=n<1?8:2;for(let e=0;e<t.count;e++)t.setX(e,t.getX(e)*r)}[`terrain`,`asphalt`,`tunnel`,`tunnel-asphalt`].includes(t)&&I(e.material,y,T?.lighting),e.visible=t!==`asphalt-crack`,e.castShadow=[`steel`,`concrete`,`rock`,`pole`,`sign-yellow`].includes(t),e.receiveShadow=[`asphalt`,`terrain`,`rock`,`shoulder`,`concrete`,`white`,`yellow`].includes(t)}),l.add(i),i}function F(t){let n=Math.max(1,e.clientWidth),r=Math.max(1,e.clientHeight),i=t===`high`?3686400:t===`standard`?2073600:1036800,a=Math.min(window.devicePixelRatio,Math.sqrt(i/(n*r))),o=Math.round(n*a),s=Math.round(r*a);(p.width!==o||p.height!==s)&&d.setSize(o,s,!1),u.aspect=n/r,u.fov=Math.max(36,Math.min(65,Math.atan(Math.tan(Math.PI/5)/u.aspect)*360/Math.PI)),u.updateProjectionMatrix(),E.castShadow=t!==`low`,E.shadow.needsUpdate=!0}function z(e,t){let n=A(e,t);u.position.set(n.x,n.z+1.6,-n.y),u.lookAt(n.x+n.dx,n.z+1.6+n.dz,-n.y-n.dy),w.position.copy(u.position),u.position.distanceToSquared(E.target.position)>100&&(E.target.position.copy(u.position),E.position.copy(u.position),E.position.x-=56,E.position.y+=84,E.position.z-=42,E.shadow.needsUpdate=!0),d.render(l,u)}function V(){p.remove();let e=new Set,t=new Set;l.traverse(n=>{n instanceof b&&(t.add(n.geometry),n instanceof r&&n.dispose(),e.add(n.material))});for(let e of t)e.dispose();for(let t of e){for(let e of Object.values(t))e instanceof g&&S.add(e);t.dispose()}for(let e of S)e.dispose(),typeof ImageBitmap<`u`&&e.image instanceof ImageBitmap&&e.image.close();E.shadow.dispose(),d.dispose()}try{let t=new Set(o.flatMap(e=>e.prefetch.flatMap(e=>e.uris.filter(e=>e.startsWith(`models/tiles/`)))));if(!t.size)throw Error(`路线缺少驾驶模型`);let n=await Promise.allSettled([i,...t].map(N));s.throwIfAborted();for(let e of n)if(e.status===`rejected`)throw e.reason;let r=B(l,s,e=>{S.add(e),d.initTexture(e)});F(`high`);async function a(){let e=performance.now();for(let t of[...S])s.throwIfAborted(),d.initTexture(t),performance.now()-e>4&&(await new Promise(e=>setTimeout(e,0)),e=performance.now())}let[c]=await Promise.all([r,d.compileAsync(l,u),a()]);s.throwIfAborted(),l.add(c),await d.compileAsync(l,u);for(let e of o)await new Promise(e=>setTimeout(e,0)),s.throwIfAborted(),z(e,0);return e.append(p),{canvas:p,render:z,resize:F,destroy:V}}catch(e){throw V(),e}finally{m.dispose()}}export{V as prepareDrive};
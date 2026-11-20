import { createWindSampler } from './windPhysics.js';

const FADE_IN_SECONDS = 0.4;
const FADE_OUT_SECONDS = 0.7;
const ANIMATION_SPEED_SCALE = 4; // Screen pixels per second for each model m/s.

function smoothstep(value) {
  const t = Math.max(0, Math.min(1, value));
  return t * t * (3 - 2 * t);
}

function createStreakBrush() {
  // Cache the highlight and soft blue outline for both map backgrounds.
  const brush = document.createElement('canvas');
  brush.width = 128;
  brush.height = 20;
  const paint = brush.getContext('2d');
  const tail = 8, head = 120, center = brush.height / 2;
  const layers = [
    { width: 14, stops: [[0, '#307dae00'], [0.4, '#307dae28'], [0.85, '#246d9c92'], [1, '#246d9c92']] },
    { width: 7, stops: [[0, '#b3dfff00'], [0.3, '#b3dfff40'], [0.76, '#d0f0ffe0'], [1, '#f1fcff']] },
  ];
  paint.lineCap = 'round';
  for (const layer of layers) {
    const gradient = paint.createLinearGradient(tail, 0, head, 0);
    for (const [offset, color] of layer.stops) gradient.addColorStop(offset, color);
    paint.strokeStyle = gradient;
    paint.lineWidth = layer.width;
    paint.beginPath();
    paint.moveTo(tail, center);
    paint.lineTo(head, center);
    paint.stroke();
  }
  return brush;
}

export function createWindOverlay(canvas, project) {
  const ctx=canvas.getContext('2d');
  const backdrop=document.createElement('canvas');
  const streakBrush = createStreakBrush();
  const reducedMotion=window.matchMedia('(prefers-reduced-motion: reduce)');
  let field, scenario, frame=0, previous=0, paused=reducedMotion.matches;
  let without=false, particles=[], bounds, width=0, height=0, origin, sx=1, sy=1;
  let particleArea;
  let sampler, labels=[], cursor=null, ux=0, uy=0;
  let labelBoxes=[];
  function screen(x,y) { return {x:origin.x+x*sx,y:origin.y-y*sy}; }
  function sample(x,y) { return without ? 1 : sampler((x-origin.x)/sx,(origin.y-y)/sy); }
  function inDomain(x,y) { return bounds && x>=bounds.x && x<=bounds.x+bounds.w && y>=bounds.y && y<=bounds.y+bounds.h; }
  function seedParticle(particle, initial = false) {
    const { left, right, top, bottom } = particleArea;
    particle.x = left + Math.random() * (right - left);
    particle.y = top + Math.random() * (bottom - top);
    particle.lifetime = 1.7 + Math.random() * 1.9;
    // Stagger the first lifetimes so the flow is populated as soon as it appears.
    particle.age = initial ? Math.random() * particle.lifetime : 0;
    particle.brushHeight = 3.5 + Math.random() * 1.6;
    particle.trailSeconds = 0.16 + Math.random() * 0.32;
    particle.opacity = 0.65 + Math.random() * 0.3;
    particle.displayRatio = sample(particle.x, particle.y);
  }

  function distanceToParticleEdge(particle) {
    const { left, right, top, bottom } = particleArea;
    return Math.min(particle.x - left, right - particle.x, particle.y - top, bottom - particle.y);
  }

  function updateParticles(previousProjection) {
    // Include a little space offscreen, so streaks can move through the viewport edge.
    const margin = 48;
    const left = Math.max(-margin, bounds.x), right = Math.min(width + margin, bounds.x + bounds.w);
    const top = Math.max(-margin, bounds.y), bottom = Math.min(height + margin, bounds.y + bounds.h);
    if (!width || !height || right <= left || bottom <= top || scenario.speed_ms <= 0) {
      particles = [];
      particleArea = null;
      return;
    }

    particleArea = { left, right, top, bottom, feather: Math.min(26, (right - left) / 4, (bottom - top) / 4) };
    const count = Math.min(650, Math.ceil((right - left) * (bottom - top) / 850));
    if (previousProjection) {
      // Keep visible streaks attached to the map when panning, zooming, or resizing.
      const scaleX = sx / previousProjection.sx, scaleY = sy / previousProjection.sy;
      particles.length = Math.min(particles.length, count);
      for (const particle of particles) {
        particle.x = origin.x + (particle.x - previousProjection.origin.x) * scaleX;
        particle.y = origin.y + (particle.y - previousProjection.origin.y) * scaleY;
        if (distanceToParticleEdge(particle) < 0) seedParticle(particle, true);
      }
    } else {
      particles = [];
    }
    while (particles.length < count) {
      const particle = {};
      seedParticle(particle, true);
      particles.push(particle);
    }
  }

  function drawStreaks(dt) {
    if (!particles.length) return;
    const baseSpeed = scenario.speed_ms * ANIMATION_SPEED_SCALE;
    const lengthBlend = 1 - Math.exp(-dt * 18);
    ctx.save();
    // All streaks share the same wind direction. Rotate the drawing axes once.
    ctx.transform(ux, uy, -uy, ux, 0, 0);
    for (const particle of particles) {
      if (dt > 0) {
        const travel = baseSpeed * sample(particle.x, particle.y) * dt;
        particle.x += ux * travel;
        particle.y += uy * travel;
        particle.age += dt;
        if (particle.age >= particle.lifetime || distanceToParticleEdge(particle) <= 0) {
          seedParticle(particle);
        } else {
          const ratio = sample(particle.x, particle.y);
          particle.displayRatio += (ratio - particle.displayRatio) * lengthBlend;
        }
      }

      const fadeIn = smoothstep(particle.age / FADE_IN_SECONDS);
      const fadeOut = smoothstep((particle.lifetime - particle.age) / FADE_OUT_SECONDS);
      const edgeFade = smoothstep(distanceToParticleEdge(particle) / particleArea.feather);
      const ratio = particle.displayRatio;
      const opacity = particle.opacity * fadeIn * fadeOut * edgeFade * (0.5 + 0.5 * ratio);
      if (opacity < 0.01) continue;

      const length = Math.min(44, 5 + baseSpeed * particle.trailSeconds) * ratio;
      const thickness = particle.brushHeight * (0.8 + 0.2 * ratio);
      const along = particle.x * ux + particle.y * uy;
      const across = -particle.x * uy + particle.y * ux;
      ctx.globalAlpha = opacity;
      ctx.drawImage(streakBrush, along - length, across - thickness / 2, length, thickness);
    }
    ctx.restore();
  }
  function drawLabel(point,text,secondary=false) {
    if (point.x<5 || point.x>width-5 || point.y<30 || point.y>height-5) return;
    ctx.font='600 11px sans-serif';
    const w=ctx.measureText(text).width+14;
    const positions=[[18,-30],[-w-18,8],[18,8],[-w-18,-30],[18,-60],[-w-18,38]];
    let placement=null;
    for(const [dx,dy] of positions) {
      const x=Math.max(3,Math.min(width-w-3,point.x+dx)),y=Math.max(3,Math.min(height-25,point.y+dy));
      if(!labelBoxes.some(b=>x<b.x+b.w+5 && x+w+5>b.x && y<b.y+27 && y+27>b.y)) {placement={x,y,w};break;}
    }
    if(!placement) return;
    const {x,y}=placement;labelBoxes.push(placement);
    ctx.strokeStyle=secondary?'#39806b':'#fff';ctx.lineWidth=1;
    ctx.beginPath();ctx.moveTo(point.x,point.y);ctx.lineTo(Math.max(x,Math.min(x+w,point.x)),Math.max(y,Math.min(y+22,point.y)));ctx.stroke();
    ctx.fillStyle=secondary?'rgba(20,71,58,.94)':'rgba(255,255,255,.96)';
    ctx.beginPath();ctx.roundRect(x,y,w,22,5);ctx.fill();
    ctx.fillStyle=secondary?'#e1fff1':'#294b3c';ctx.fillText(text,x+7,y+15);
    ctx.beginPath();ctx.arc(point.x,point.y,3,0,2*Math.PI);ctx.fill();
  }
  function draw(timestamp=0) {
    frame=0;ctx.clearRect(0,0,width,height);
    if (!field || !scenario || !bounds) return;
    ctx.drawImage(backdrop,0,0,width,height);
    const animating = !paused && !document.hidden && particles.length > 0;
    const dt = animating && previous ? Math.min(0.05, Math.max(0, (timestamp - previous) / 1000)) : 0;
    previous = timestamp;
    drawStreaks(dt);
    labelBoxes=[];
    if(cursor && inDomain(cursor.x,cursor.y)) drawLabel(cursor,`${(scenario.speed_ms*sample(cursor.x,cursor.y)).toFixed(1)} м/с · −${Math.round((1-sample(cursor.x,cursor.y))*100)}%`,true);
    for(const label of labels) drawLabel(label.point,`${label.title}: ${(scenario.speed_ms*sample(label.point.x,label.point.y)).toFixed(1)} м/с`,label.sheltered);
    if (animating) frame=requestAnimationFrame(draw);
  }
  function repaint(){cancelAnimationFrame(frame);previous=0;draw();}
  function visibility(){repaint();}
  document.addEventListener('visibilitychange',visibility);
  function onMotionChange(event){paused=event.matches;repaint();}
  reducedMotion.addEventListener('change',onMotionChange);

  function rebuildBackdrop(parcel) {
    backdrop.width=Math.ceil(width);backdrop.height=Math.ceil(height);
    const bc=backdrop.getContext('2d'), step=5;
    const nx=Math.ceil(width/step)+1, ny=Math.ceil(height/step)+1;
    const heat=document.createElement('canvas');heat.width=nx;heat.height=ny;
    const hc=heat.getContext('2d'), pixels=hc.createImageData(nx,ny), ratios=[];
    for(let y=0;y<ny;y++)for(let x=0;x<nx;x++) {
      const px=x*step,py=y*step;
      const ratio=inDomain(px,py)?sample(px,py):1;
      ratios.push(ratio);
      // Ambient flow stays transparent; only the calculated wake is coloured.
      const deficit=1-ratio, i=(y*nx+x)*4;
      pixels.data.set([28,155+Math.round(50*ratio),143,Math.round(Math.min(.72,deficit*1.65)*255)],i);
    }
    hc.putImageData(pixels,0,0);bc.drawImage(heat,0,0,(nx-1)*step,(ny-1)*step);
    const contour=new Path2D();
    for(let y=0;y<ny-1;y++)for(let x=0;x<nx-1;x++) {
      const corners=[[x*step,y*step,ratios[y*nx+x]],[(x+1)*step,y*step,ratios[y*nx+x+1]],[(x+1)*step,(y+1)*step,ratios[(y+1)*nx+x+1]],[x*step,(y+1)*step,ratios[(y+1)*nx+x]]];
      const hits=[];
      for(let k=0;k<4;k++) {const a=corners[k],b=corners[(k+1)%4];if((a[2]<.9)!==(b[2]<.9)){const t=(.9-a[2])/(b[2]-a[2]);hits.push([a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])]);}}
      for(let k=0;k+1<hits.length;k+=2){contour.moveTo(...hits[k]);contour.lineTo(...hits[k+1]);}
    }
    bc.setLineDash([5,4]);bc.strokeStyle='#d0ffee';bc.lineWidth=1.4;bc.stroke(contour);bc.setLineDash([]);
    // Keep the parcel identifiable inside the larger wind domain.
    bc.beginPath();parcel.forEach((p,i)=>{const v=project(p.lon,p.lat);if(i)bc.lineTo(v.x,v.y);else bc.moveTo(v.x,v.y);});bc.closePath();
    bc.fillStyle='rgba(239,186,77,.06)';bc.fill();
    labels=[];
    if (!without && field.belts_xy.length) {
      const localUx=ux, localUy=-uy;
      let best=null,bestRatio=1;
      for(const b of field.belts_xy) {
        const mid=[(b.a[0]+b.b[0])/2,(b.a[1]+b.b[1])/2];
        const r=sampler(mid[0]+localUx*field.model.height,mid[1]+localUy*field.model.height);
        if(r<bestRatio){bestRatio=r;best=mid;}
      }
      if(best) for(const [h,title,sheltered] of [[-3,'До полосы',false],[2,'За полосой',true],[20,'20H',false]]) {
        const point=screen(best[0]+localUx*h*field.model.height,best[1]+localUy*h*field.model.height);
        labels.push({point,title,sheltered});
      }
    }
  }
  return {
    get paused(){return paused;},
    setPaused(value){paused=value;repaint();},
    inspect(x,y){cursor=Number.isFinite(x)?{x,y}:null;if(paused)repaint();return cursor&&sampler&&inDomain(x,y)?scenario.speed_ms*sample(x,y):null;},
    update(nextField,nextScenario,parcel,showWithout=false) {
      const sameFlow = origin && nextField === field && nextScenario === scenario && without === showWithout;
      const previousProjection = sameFlow ? { origin, sx, sy } : null;
      field=nextField;scenario=nextScenario;without=showWithout;cursor=null;
      width=canvas.clientWidth;height=canvas.clientHeight;
      const dpr=Math.min(window.devicePixelRatio||1,2);
      canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);
      if (!field?.model || !scenario || !parcel || !width || !height) {
        field = scenario = bounds = sampler = particleArea = null;
        particles = [];
        repaint();
        return;
      }
      origin=project(...field.origin);
      const metresPerDegree=Math.PI/180*6371008.8;
      sx=project(field.origin[0]+1/(metresPerDegree*Math.cos(field.origin[1]*Math.PI/180)),field.origin[1]).x-origin.x;
      sy=origin.y-project(field.origin[0],field.origin[1]+1/metresPerDegree).y;
      const sw=screen(field.bounds_xy[0],field.bounds_xy[1]), ne=screen(field.bounds_xy[2],field.bounds_xy[3]);
      bounds={x:sw.x,y:ne.y,w:ne.x-sw.x,h:sw.y-ne.y};
      const a=(scenario.wind_from+180)*Math.PI/180;ux=Math.sin(a);uy=-Math.cos(a);
      sampler=createWindSampler(field,scenario.wind_from);
      rebuildBackdrop(parcel);
      updateParticles(previousProjection);
      repaint();
    },
    destroy(){cancelAnimationFrame(frame);document.removeEventListener('visibilitychange',visibility);reducedMotion.removeEventListener('change',onMotionChange);},
  };
}

/* Golden Layout 2.6.0: virtual binding preserves NiceGUI/Vue ownership. */
window.MarketWorkspace = {
  grid: null, ready: false, loading: false, bindings: new Map(),
  storage: 'marketpulse.dock.v3',
  read(key, fallback) { try {return JSON.parse(localStorage.getItem(key)) ?? fallback;} catch (_) {return fallback;} },
  init(selector) {
    enableLiveSplitters();
    this.root = document.querySelector(selector);
    this.host = this.root.querySelector('.dock-layout');
    this.panels = this.root.querySelector('.dock-panels');
    this.mobile = innerWidth < 700;
    this.grid = new GoldenLayout.VirtualLayout(this.host,
      (container, config) => this.bind(container, config),
      container => {const b=this.bindings.get(container); if(b){b.observer.disconnect();b.el.style.display='none';} this.bindings.delete(container);});
    this.grid.on('stateChanged', () => {if(!this.loading&&!this.isResizing) this.save();});
    this.grid.on('itemDestroyed', event => {
      const item=event.target;
      if (!this.loading && item.isComponent) emitEvent('dock_closed', {id:item.container.state.id});
    });
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(this.root.parentElement);
    window.addEventListener('resize', () => this.resize());
    return true;
  },
  elements() {return [...this.panels.querySelectorAll(':scope > .dock-panel')];},
  bind(container, config) {
    const el=this.panels.querySelector(`[data-panel-id="${CSS.escape(config.componentState.id)}"]`);
    if (!el) throw new Error('Missing panel content');
    const rect = (c,w,h) => {
      const a=c.element.getBoundingClientRect(), b=this.panels.getBoundingClientRect();
      Object.assign(el.style,{left:(a.left-b.left)+'px',top:(a.top-b.top)+'px',width:w+'px',height:h+'px'});
    };
    container.virtualRectingRequiredEvent=rect;
    container.virtualVisibilityChangeRequiredEvent=(c,visible)=>{el.style.display=visible?'flex':'none';};
    container.virtualZIndexChangeRequiredEvent=(c,logical,z)=>{el.style.zIndex=z;};
    const label=el.querySelector('.panel-title');
    const observer=new MutationObserver(()=>container.setTitle(label.textContent));
    if(label) observer.observe(label,{childList:true,characterData:true,subtree:true});
    this.bindings.set(container,{el,observer});
    return {component:el,virtual:true};
  },
  component(el) {
    return {type:'component',componentType:'pulse',title:el.querySelector('.panel-title')?.textContent||'Окно',
      componentState:{id:el.dataset.panelId},isClosable:true,reorderEnabled:!this.isLocked};
  },
  automatic() {
    const els=this.elements();
    if(this.mobile) return {type:'column',content:els.map(e=>this.component(e))};
    const watch=els.find(e=>e.dataset.panelType==='watchlist');
    const charts=els.filter(e=>e.dataset.panelType==='chart'), tools=els.filter(e=>!['chart','watchlist'].includes(e.dataset.panelType));
    const cols=charts.length<=2?1:charts.length<=4?2:charts.length<=9?3:4;
    const rows=[];
    for(let i=0;i<charts.length;i+=Math.max(cols,1))rows.push({type:'row',content:charts.slice(i,i+cols).map(e=>this.component(e))});
    const center=rows.length===1?rows[0]:{type:'column',content:rows};
    const content=[];
    if(watch)content.push({...this.component(watch),width:16});
    if(charts.length)content.push({...center,width:tools.length?60:84});
    if(tools.length)content.push({type:'column',width:charts.length?24:84,content:tools.map(e=>({...this.component(e),height:tools.length===2?(e.dataset.panelType==='feed'?70:30):100/tools.length}))});
    return {type:'row',content};
  },
  prune(node, ids) {
    if (!node) return null;
    if(node.type==='component') return ids.has(node.componentState?.id)?node:null;
    if(!['row','column','stack'].includes(node.type)||!Array.isArray(node.content)) return null;
    const content=node.content.map(n=>this.prune(n,ids)).filter(Boolean);
    if(!content.length) return null;
    return {...node,content};
  },
  sync(saved) {
    this.loading=true;
    const ids=new Set(this.elements().map(e=>e.dataset.panelId));
    let root=this.prune(saved?.root, ids);
    const inTree=new Set();
    const walk=n=>{if(!n)return;if(n.type==='component')inTree.add(n.componentState.id);else(n.content||[]).forEach(walk);}; walk(root);
    if(this.mobile||!root||ids.size!==inTree.size) root=this.automatic();
    const count=this.elements().filter(e=>e.dataset.panelType==='chart').length;
    const rows=count<=2?count:count<=4?2:count<=9?Math.ceil(count/3):Math.ceil(count/4);
    this.root.style.minHeight=(this.mobile?this.elements().length*230:Math.max(330,rows*175))+'px';
    try {
      this.grid.loadLayout({root:ids.size?root:undefined,
        settings:{constrainDragToContainer:true,reorderEnabled:!this.isLocked,responsiveMode:'none'},
        dimensions:{borderWidth:6,borderGrabWidth:14,headerHeight:32,defaultMinItemHeight:'110px',defaultMinItemWidth:'140px',dragProxyWidth:220,dragProxyHeight:80},
        header:{popout:false,close:'Закрыть окно',maximise:'Развернуть',minimise:'Восстановить',tabDropdown:'Другие вкладки'}});
      this.grid.setSize(this.host.clientWidth,this.host.clientHeight);
    } finally {this.loading=false;}
    this.locked(!!this.isLocked);
    return this.save();
  },
  save() {
    if(!this.grid?.isInitialised) return null;
    const config=GoldenLayout.LayoutConfig.fromResolved(this.grid.saveLayout());
    if(!this.loading&&!this.mobile&&!this.isResizing) localStorage.setItem(this.storage,JSON.stringify(config));
    return config;
  },
  clear() {this.loading=true;this.grid.clear();this.loading=false;return true;},
  remove(id) {
    for(const [container] of this.bindings) if(container.state.id===id){container.parent.remove();break;}
  },
  focus(id) {
    for(const [container,b] of this.bindings) if(container.state.id===id){container.focus();b.el.scrollIntoView({block:'nearest'});break;}
    return true;
  },
  maximise(id) {for(const [c] of this.bindings)if(c.state.id===id)c.parent.parent.toggleMaximise();return true;},
  locked(value) {
    this.isLocked=value;
    this.root.classList.toggle('is-locked',value);
    if(this.grid.layoutConfig) this.grid.layoutConfig.settings.reorderEnabled=!value;
    for(const [c] of this.bindings) if(c.tab) c.tab.reorderEnabled=!value;
    return true;
  },
  resize() {
    if(!this.grid?.isInitialised) return;
    const mobile=innerWidth<700;
    if(mobile!==this.mobile){this.mobile=mobile;this.sync(mobile?null:this.read(this.storage,null));}
    else this.grid.setSize(this.host.clientWidth,this.host.clientHeight);
  }
};

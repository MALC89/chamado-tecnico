/**
 * Camada de Banco de Dados Relacional (SQLite Backend API + Persistência Sincronizada)
 * Inicializado 100% ZERADO para cadastro real do zero.
 * Suporta Múltiplos Clientes de Contrato Fixo, Hierarquia (Admin, Técnico, Usuário), Temas e Fotos.
 */

const STORAGE_KEY = 'helpdesk_contrato_fixo_clean_v2';
const SESSION_KEY = 'helpdesk_active_session_v2';

const EMPTY_DATA = {
  contract: {
    clientName: '',
    cnpj: '',
    contractNumber: '',
    planType: 'Contrato Fixo Mensal',
    monthlyHoursQuota: 0,
    slaTargetPercent: 95,
    managerName: '',
    status: 'Ativo',
    adminUser: 'admin',
    adminPassword: 'admin123',
    companyName: 'ServiceDesk Pro',
    companyLogo: '',
    loginSubtitle: 'Portal de Chamados Técnicos & Controle de SLA',
    supportContact: '',
    adminAvatar: '',
    themeColor: 'indigo',
    businessHoursStart: '08:00',
    businessHoursEnd: '18:00',
    businessDays: '1,2,3,4,5',
    lunchBreakEnabled: true,
    lunchStart: '12:00',
    lunchEnd: '13:00'
  },
  cloudConfig: {
    provider: 'sqlite', // 'sqlite' | 'supabase' | 'rest_postgres'
    endpointUrl: '',
    apiKey: '',
    autoSync: true,
    lastSync: null
  },
  clients: [],
  users: [],
  equipment: [],
  problemTypes: [],
  tickets: [],
  solutions: [],
  networkRouters: [],
  networkAlerts: []
};

class DatabaseService {
  constructor() {
    // Limpa chave antiga que continha dados de demonstração
    localStorage.removeItem('helpdesk_contrato_fixo_v1');
    this.state = this.loadLocalCache();
    if (!Array.isArray(this.state.clients)) {
      this.state.clients = [];
    }
    if (!Array.isArray(this.state.equipment)) {
      this.state.equipment = [];
    }
    if (!Array.isArray(this.state.solutions)) {
      this.state.solutions = [];
    }
    if (!Array.isArray(this.state.networkRouters)) {
      this.state.networkRouters = [];
    }
    if (!Array.isArray(this.state.networkAlerts)) {
      this.state.networkAlerts = [];
    }
    this.sqliteConnected = false;
    this.lastStateSignature = this.computeStateSignature(this.state);
    this.onRealtimeUpdateCallback = null;

    // Canal de comunicação instantânea entre abas do mesmo navegador
    try {
      this.broadcastChannel = new BroadcastChannel('servicedesk_realtime_sync');
      this.broadcastChannel.onmessage = (event) => {
        if (event.data && event.data.type === 'STATE_MUTATED') {
          this.syncFromServer();
        }
      };
    } catch (_) {
      this.broadcastChannel = null;
    }
  }

  computeStateSignature(st) {
    if (!st) return '';
    const ticketsPart = (st.tickets || []).map((t) => [
      t.id,
      t.status,
      t.technician,
      t.hoursSpent,
      t.problemFound || '',
      t.servicePerformed || '',
      t.priority,
      t.slaHours,
      t.equipmentId || '',
      t.firstResponseDueAt || '',
      t.firstRespondedAt || '',
      t.title,
      t.assignedAt || '',
      t.startedAt || '',
      (t.notes || []).length
    ]);
    const equipmentPart = (st.equipment || []).map((e) => [
      e.id,
      e.serialNumber,
      e.name,
      e.type,
      e.clientId
    ]);
    const solutionsPart = (st.solutions || []).map((s) => [
      s.id,
      s.title,
      (s.attachments || []).length
    ]);
    const usersPart = (st.users || []).map((u) => [u.id, u.name, u.isBlocked, u.accessRole, u.clientId]);
    const clientsPart = (st.clients || []).map((c) => [c.id, c.name, c.monthlyHoursQuota, c.status]);
    const contractPart = [
      st.contract?.businessHoursStart || '',
      st.contract?.businessHoursEnd || '',
      st.contract?.businessDays || '',
      st.contract?.lunchBreakEnabled !== false ? 1 : 0,
      st.contract?.lunchStart || '',
      st.contract?.lunchEnd || ''
    ];
    const routersPart = (st.networkRouters || []).map((r) => [
      r.id,
      r.name,
      r.ipAddress,
      r.isOnline ? 1 : 0,
      r.internetStatus || '',
      r.securityStatus || '',
      r.cpuLoad || 0,
      r.lastCheckedAt || '',
      (r.wanLinks || []).map((l) => `${l.id}:${l.status}`).join(',')
    ]);
    const alertsPart = (st.networkAlerts || []).slice(0, 30).map((a) => [
      a.id,
      a.acknowledged ? 1 : 0,
      a.whatsappSent ? 1 : 0
    ]);
    return JSON.stringify({ ticketsPart, equipmentPart, solutionsPart, usersPart, clientsPart, contractPart, routersPart, alertsPart });
  }

  diffTicketChanges(oldTickets, newTickets) {
    const events = [];
    const oldMap = new Map((oldTickets || []).map((t) => [t.id, t]));

    for (const next of newTickets || []) {
      const prev = oldMap.get(next.id);
      if (!prev) {
        events.push({ type: 'NEW_TICKET', ticket: next });
        continue;
      }
      if (prev.technician !== next.technician) {
        events.push({
          type: 'ASSIGNED_TECH',
          ticket: next,
          previousTechnician: prev.technician,
          newTechnician: next.technician
        });
      }
      if (!prev.startedAt && next.startedAt) {
        events.push({
          type: 'TICKET_STARTED',
          ticket: next
        });
      }
      if (prev.status !== 'Resolvido' && next.status === 'Resolvido') {
        events.push({
          type: 'TICKET_FINALIZED',
          ticket: next
        });
      } else if (prev.status !== next.status) {
        events.push({
          type: 'STATUS_CHANGED',
          ticket: next,
          previousStatus: prev.status,
          newStatus: next.status
        });
      }
      const prevNotesLen = (prev.notes || []).length;
      const nextNotesLen = (next.notes || []).length;
      if (nextNotesLen > prevNotesLen) {
        const lastNote = next.notes[nextNotesLen - 1];
        events.push({
          type: 'NEW_NOTE',
          ticket: next,
          note: lastNote
        });
      }
    }
    return events;
  }

  loadLocalCache() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) {
        const initial = JSON.parse(JSON.stringify(EMPTY_DATA));
        localStorage.setItem(STORAGE_KEY, JSON.stringify(initial));
        return initial;
      }
      return JSON.parse(raw);
    } catch (e) {
      return JSON.parse(JSON.stringify(EMPTY_DATA));
    }
  }

  saveLocalCache(broadcast = true) {
    this.lastStateSignature = this.computeStateSignature(this.state);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(this.state));
    } catch (_) {}
    if (broadcast && this.broadcastChannel) {
      try {
        this.broadcastChannel.postMessage({ type: 'STATE_MUTATED', ts: Date.now() });
      } catch (_) {}
    }
  }

  async initFromServer() {
    try {
      const res = await fetch('/api/state', { cache: 'no-store' });
      if (res.ok) {
        const serverState = await res.json();
        this.state = {
          ...this.state,
          contract: { ...this.state.contract, ...serverState.contract },
          clients: serverState.clients || [],
          users: serverState.users || [],
          equipment: serverState.equipment || [],
          problemTypes: serverState.problemTypes || [],
          tickets: serverState.tickets || [],
          solutions: serverState.solutions || [],
          networkRouters: serverState.networkRouters || [],
          networkAlerts: serverState.networkAlerts || []
        };
        this.sqliteConnected = true;
        this.saveLocalCache(false);
        return true;
      }
    } catch (_) {
      this.sqliteConnected = false;
    }
    return false;
  }

  async syncFromServer() {
    try {
      const res = await fetch('/api/state', { cache: 'no-store' });
      if (!res.ok) return { changed: false, events: [] };
      const serverState = await res.json();
      this.sqliteConnected = true;

      const nextSig = this.computeStateSignature(serverState);
      if (nextSig === this.lastStateSignature) {
        return { changed: false, events: [] };
      }

      const oldTickets = this.state.tickets || [];
      const newTickets = serverState.tickets || [];
      const events = this.diffTicketChanges(oldTickets, newTickets);

      const oldAlertIds = new Set((this.state.networkAlerts || []).map((a) => a.id));
      for (const al of (serverState.networkAlerts || [])) {
        if (!oldAlertIds.has(al.id) && !al.acknowledged) {
          events.push({ type: 'NETWORK_ALERT', alert: al });
        }
      }

      this.state = {
        ...this.state,
        contract: { ...this.state.contract, ...serverState.contract },
        clients: serverState.clients || [],
        users: serverState.users || [],
        equipment: serverState.equipment || [],
        problemTypes: serverState.problemTypes || [],
        tickets: newTickets,
        solutions: serverState.solutions || [],
        networkRouters: serverState.networkRouters || [],
        networkAlerts: serverState.networkAlerts || []
      };
      this.saveLocalCache(false);

      if (typeof this.onRealtimeUpdateCallback === 'function') {
        this.onRealtimeUpdateCallback(events);
      }
      return { changed: true, events };
    } catch (_) {
      // Fallback para sincronização via localStorage quando offline
      const cached = this.loadLocalCache();
      const nextSig = this.computeStateSignature(cached);
      if (nextSig !== this.lastStateSignature) {
        const events = this.diffTicketChanges(this.state.tickets || [], cached.tickets || []);
        this.state = cached;
        this.lastStateSignature = nextSig;
        if (typeof this.onRealtimeUpdateCallback === 'function') {
          this.onRealtimeUpdateCallback(events);
        }
        return { changed: true, events };
      }
      return { changed: false, events: [] };
    }
  }

  // --- AUTENTICAÇÃO E SESSÃO (ADMIN vs TÉCNICO vs USUÁRIO DO CLIENTE) ---
  getSession() {
    try {
      const raw = sessionStorage.getItem(SESSION_KEY) || localStorage.getItem(SESSION_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (_) {
      return null;
    }
  }

  setSession(sessionObj) {
    if (!sessionObj) {
      sessionStorage.removeItem(SESSION_KEY);
      localStorage.removeItem(SESSION_KEY);
      return;
    }
    const serialized = JSON.stringify(sessionObj);
    sessionStorage.setItem(SESSION_KEY, serialized);
    localStorage.setItem(SESSION_KEY, serialized);
  }

  async login(identifier, password) {
    const cleanId = (identifier || '').trim();
    const cleanPass = (password || '').trim();

    if (this.sqliteConnected) {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ identifier: cleanId, password: cleanPass })
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || 'Falha na autenticação.');
      }
      this.setSession(data.session);
      return data.session;
    }

    // Fallback caso aberto direto via file://
    const adminUser = (this.state.contract.adminUser || 'admin').trim();
    const adminPass = (this.state.contract.adminPassword || 'admin123').trim();
    if (
      [adminUser.toLowerCase(), 'admin', 'admin@admin.com'].includes(cleanId.toLowerCase()) &&
      [adminPass, 'admin123'].includes(cleanPass)
    ) {
      const session = {
        role: 'ADMIN',
        name: 'Administrador Geral',
        email: adminUser,
        department: 'Diretoria / Gestão TI',
        userId: null,
        clientId: '',
        mustChangePassword: false,
        avatar: this.state.contract.adminAvatar || '',
        themeColor: this.state.contract.themeColor || 'indigo'
      };
      this.setSession(session);
      return session;
    }

    const foundUser = this.state.users.find(
      (u) =>
        (u.email.toLowerCase() === cleanId.toLowerCase() ||
          (u.name || '').toLowerCase() === cleanId.toLowerCase()) &&
        (u.password || '123456') === cleanPass
    );
    if (foundUser) {
      if (foundUser.isBlocked) {
        throw new Error('Acesso bloqueado pelo Administrador. Entre em contato com a gestão do contrato.');
      }
      const userAccessRole = ['ADMIN', 'TECH', 'USER'].includes(foundUser.accessRole)
        ? foundUser.accessRole
        : 'USER';
      const session = {
        role: userAccessRole,
        userId: foundUser.id,
        clientId: foundUser.clientId || '',
        name: foundUser.name,
        email: foundUser.email,
        phone: foundUser.phone || '',
        department: foundUser.department,
        jobRole: foundUser.role,
        isVip: Boolean(foundUser.isVip),
        mustChangePassword: foundUser.mustChangePassword !== undefined ? Boolean(foundUser.mustChangePassword) : true,
        avatar: foundUser.avatar || '',
        themeColor: foundUser.themeColor || this.state.contract.themeColor || 'indigo'
      };
      this.setSession(session);
      return session;
    }

    throw new Error('E-mail/login ou senha inválidos.');
  }

  async resetAllPasswordsToDefault() {
    if (this.sqliteConnected) {
      const res = await fetch('/api/auth/reset-passwords', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state;
      }
    }
    this.state.contract.adminUser = 'admin';
    this.state.contract.adminPassword = 'admin123';
    this.state.users = (this.state.users || []).map((u) => ({
      ...u,
      password: '123456',
      isBlocked: false,
      mustChangePassword: true
    }));
    this.saveLocalCache();
    return this.state;
  }

  logout() {
    this.setSession(null);
  }

  // --- ZERAR BANCO DE DADOS ---
  async clearAllDatabase() {
    if (this.sqliteConnected) {
      const res = await fetch('/api/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      if (res.ok) {
        const data = await res.json();
        this.state = { ...this.state, ...data.state };
        this.saveLocalCache();
        return this.state;
      }
    }
    this.state = JSON.parse(JSON.stringify(EMPTY_DATA));
    this.saveLocalCache();
    return this.state;
  }

  // --- CONTRATO GERAL / BRANDING & CLOUD ---
  getContract() {
    return this.state.contract;
  }

  async updateContract(data) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/contract', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data)
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.contract;
      }
    }
    this.state.contract = { ...this.state.contract, ...data };
    this.saveLocalCache();
    return this.state.contract;
  }

  getCloudConfig() {
    return this.state.cloudConfig;
  }

  updateCloudConfig(config) {
    this.state.cloudConfig = { ...this.state.cloudConfig, ...config };
    this.saveLocalCache();
    return this.state.cloudConfig;
  }

  // --- MÚLTIPLOS CLIENTES DE CONTRATO FIXO ---
  getClients() {
    return [...(this.state.clients || [])];
  }

  async addClient(clientData) {
    const payload = {
      name: (clientData.name || '').trim(),
      cnpj: (clientData.cnpj || '').trim(),
      contractNumber: (clientData.contractNumber || '').trim(),
      planType: (clientData.planType || 'Contrato Fixo Mensal').trim(),
      monthlyHoursQuota: Number(clientData.monthlyHoursQuota) || 0,
      slaTargetPercent: Number(clientData.slaTargetPercent) || 95,
      managerName: (clientData.managerName || '').trim(),
      phone: (clientData.phone || '').trim(),
      status: clientData.status || 'Ativo'
    };

    if (!payload.name) {
      throw new Error('Informe a Razão Social / Nome da Empresa Cliente.');
    }

    if (this.sqliteConnected) {
      const res = await fetch('/api/clients', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const out = await res.json();
      if (!res.ok || !out.ok) {
        throw new Error(out.error || 'Erro ao cadastrar cliente de contrato.');
      }
      this.state = { ...this.state, ...out.state };
      this.saveLocalCache();
      return this.state.clients.find((c) => c.id === out.clientId) || this.state.clients[0];
    }

    const newClient = {
      id: 'cli-' + Date.now().toString(36),
      ...payload,
      createdAt: new Date().toISOString()
    };
    this.state.clients.unshift(newClient);
    if (!this.state.contract.clientName) {
      this.state.contract.clientName = newClient.name;
      this.state.contract.cnpj = newClient.cnpj;
      this.state.contract.contractNumber = newClient.contractNumber;
      this.state.contract.monthlyHoursQuota = newClient.monthlyHoursQuota;
      this.state.contract.slaTargetPercent = newClient.slaTargetPercent;
      this.state.contract.managerName = newClient.managerName;
    }
    this.saveLocalCache();
    return newClient;
  }

  async updateClient(id, updates) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/clients/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, ...updates })
      });
      const out = await res.json();
      if (!res.ok || !out.ok) {
        throw new Error(out.error || 'Erro ao atualizar cliente de contrato.');
      }
      this.state = { ...this.state, ...out.state };
      this.saveLocalCache();
      return this.state.clients.find((c) => c.id === id);
    }

    const idx = this.state.clients.findIndex((c) => c.id === id);
    if (idx === -1) throw new Error('Cliente não encontrado.');
    this.state.clients[idx] = { ...this.state.clients[idx], ...updates };
    this.saveLocalCache();
    return this.state.clients[idx];
  }

  async deleteClient(id) {
    if (this.sqliteConnected) {
      const res = await fetch(`/api/clients/${id}`, { method: 'DELETE' });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }
    this.state.clients = this.state.clients.filter((c) => c.id !== id);
    this.state.users.forEach((u) => {
      if (u.clientId === id) u.clientId = '';
    });
    this.state.tickets.forEach((t) => {
      if (t.clientId === id) t.clientId = '';
    });
    this.saveLocalCache();
  }

  // --- USUÁRIOS & PERFIL ---
  getUsers() {
    return [...this.state.users];
  }

  async addUser(user) {
    const accessRole = ['ADMIN', 'TECH', 'USER'].includes(user.accessRole) ? user.accessRole : 'USER';
    const payload = {
      name: user.name.trim(),
      email: user.email.trim().toLowerCase(),
      password: (user.password || '123456').trim(),
      phone: user.phone?.trim() || '',
      department: user.department.trim(),
      role: user.role?.trim() || '',
      accessRole,
      clientId: user.clientId || '',
      isVip: Boolean(user.isVip),
      isBlocked: Boolean(user.isBlocked),
      mustChangePassword: user.mustChangePassword !== undefined ? Boolean(user.mustChangePassword) : true,
      avatar: user.avatar || '',
      themeColor: user.themeColor || 'indigo'
    };

    if (this.sqliteConnected) {
      const res = await fetch('/api/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const out = await res.json();
      if (!res.ok || !out.ok) {
        throw new Error(out.error || 'Erro ao salvar usuário no banco SQLite.');
      }
      this.state = { ...this.state, ...out.state };
      this.saveLocalCache();
      return this.state.users.find((u) => u.id === out.userId) || this.state.users[0];
    }

    if (this.state.users.some((u) => u.email.toLowerCase() === payload.email)) {
      throw new Error('Já existe um usuário cadastrado com este e-mail.');
    }

    const newUser = {
      id: 'usr-' + Date.now().toString(36),
      ...payload,
      createdAt: new Date().toISOString()
    };
    this.state.users.unshift(newUser);
    this.saveLocalCache();
    return newUser;
  }

  async updateUser(id, updates) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/users/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, ...updates })
      });
      const out = await res.json();
      if (!res.ok || !out.ok) {
        throw new Error(out.error || 'Erro ao atualizar usuário.');
      }
      this.state = { ...this.state, ...out.state };
      this.saveLocalCache();
      return this.state.users.find((u) => u.id === id);
    }

    const idx = this.state.users.findIndex((u) => u.id === id);
    if (idx === -1) throw new Error('Usuário não encontrado.');
    this.state.users[idx] = { ...this.state.users[idx], ...updates };
    this.saveLocalCache();
    return this.state.users[idx];
  }

  async updateMyProfile(payload) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/profile/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const out = await res.json();
      if (!res.ok || !out.ok) {
        throw new Error(out.error || 'Erro ao atualizar configurações do perfil.');
      }
      this.state = { ...this.state, ...out.state };
      this.saveLocalCache();
    } else {
      if (!payload.userId) {
        if (payload.newPassword) this.state.contract.adminPassword = payload.newPassword;
        if (payload.avatar !== undefined) this.state.contract.adminAvatar = payload.avatar;
        if (payload.themeColor) this.state.contract.themeColor = payload.themeColor;
      } else {
        const idx = this.state.users.findIndex((u) => u.id === payload.userId);
        if (idx !== -1) {
          if (payload.newPassword) {
            this.state.users[idx].password = payload.newPassword;
            this.state.users[idx].mustChangePassword = false;
          }
          if (payload.avatar !== undefined) this.state.users[idx].avatar = payload.avatar;
          if (payload.themeColor) this.state.users[idx].themeColor = payload.themeColor;
          if (payload.name) this.state.users[idx].name = payload.name;
          if (payload.phone !== undefined) this.state.users[idx].phone = payload.phone;
        }
      }
      this.saveLocalCache();
    }

    // Sincroniza sessão ativa
    const session = this.getSession();
    if (session) {
      if (payload.name) session.name = payload.name;
      if (payload.phone !== undefined) session.phone = payload.phone;
      if (payload.avatar !== undefined) session.avatar = payload.avatar;
      if (payload.themeColor) session.themeColor = payload.themeColor;
      if (payload.newPassword) session.mustChangePassword = false;
      this.setSession(session);
    }
    return session;
  }

  async deleteUser(id) {
    if (this.sqliteConnected) {
      const res = await fetch(`/api/users/${id}`, { method: 'DELETE' });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }
    this.state.users = this.state.users.filter((u) => u.id !== id);
    this.saveLocalCache();
  }

  // --- TIPOS DE PROBLEMA & SLA ---
  getProblemTypes() {
    return [...this.state.problemTypes];
  }

  async addProblemType(problem) {
    const payload = {
      name: problem.name.trim(),
      category: problem.category.trim(),
      defaultSlaHours: Number(problem.defaultSlaHours) || 4,
      priority: problem.priority || 'Média',
      description: problem.description?.trim() || ''
    };

    if (this.sqliteConnected) {
      const res = await fetch('/api/problems', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.problemTypes.find((p) => p.id === out.problemId);
      }
    }

    const newProblem = {
      id: 'prb-' + Date.now().toString(36),
      ...payload
    };
    this.state.problemTypes.push(newProblem);
    this.saveLocalCache();
    return newProblem;
  }

  async deleteProblemType(id) {
    if (this.sqliteConnected) {
      const res = await fetch(`/api/problems/${id}`, { method: 'DELETE' });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }
    this.state.problemTypes = this.state.problemTypes.filter((p) => p.id !== id);
    this.saveLocalCache();
  }

  // --- AUXILIAR: CÁLCULO DE VENCIMENTO EM HORÁRIO COMERCIAL / EXPEDIENTE ÚTIL (COM PAUSA DE ALMOÇO) ---
  calculateBusinessDue(startDate, slaHours, config = null) {
    const contract = config || this.state.contract || {};
    const startStr = contract.businessHoursStart || '08:00';
    const endStr = contract.businessHoursEnd || '18:00';
    const daysStr = contract.businessDays || '1,2,3,4,5';
    const lunchEnabled = contract.lunchBreakEnabled !== false && contract.lunchBreakEnabled !== 0 && contract.lunchBreakEnabled !== '0';
    const lunchStartStr = contract.lunchStart || '12:00';
    const lunchEndStr = contract.lunchEnd || '13:00';

    let sh = 8, sm = 0, eh = 18, em = 0;
    try {
      const [pSh, pSm] = startStr.split(':').map(Number);
      const [pEh, pEm] = endStr.split(':').map(Number);
      if (!isNaN(pSh)) { sh = pSh; sm = pSm || 0; }
      if (!isNaN(pEh)) { eh = pEh; em = pEm || 0; }
    } catch (_) {}

    let lsh = 12, lsm = 0, leh = 13, lem = 0, hasLunch = Boolean(lunchEnabled);
    if (hasLunch) {
      try {
        const [pLsh, pLsm] = lunchStartStr.split(':').map(Number);
        const [pLeh, pLem] = lunchEndStr.split(':').map(Number);
        if (!isNaN(pLsh) && !isNaN(pLeh)) {
          lsh = pLsh; lsm = pLsm || 0;
          leh = pLeh; lem = pLem || 0;
          const openM = sh * 60 + sm;
          const closeM = eh * 60 + em;
          const lOpenM = lsh * 60 + lsm;
          const lCloseM = leh * 60 + lem;
          if (!(openM < lOpenM && lOpenM < lCloseM && lCloseM < closeM)) {
            hasLunch = false;
          }
        } else {
          hasLunch = false;
        }
      } catch (_) {
        hasLunch = false;
      }
    }

    const allowedDays = daysStr.split(',').map((x) => Number(x.trim())).filter((x) => !isNaN(x) && x >= 1 && x <= 7);
    const validDays = allowedDays.length > 0 ? allowedDays : [1, 2, 3, 4, 5];

    let curr = new Date(startDate);
    let remainingMinutes = Math.round(Number(slaHours) * 60);
    const maxSteps = 60 * 24 * 60;
    let step = 0;

    while (remainingMinutes > 0 && step < maxSteps) {
      const jsDay = curr.getDay(); // 0=Dom, 1=Seg, ..., 6=Sab
      const isoDay = jsDay === 0 ? 7 : jsDay;
      const currMin = curr.getHours() * 60 + curr.getMinutes();
      const openMin = sh * 60 + sm;
      const closeMin = eh * 60 + em;

      if (!validDays.includes(isoDay) || currMin >= closeMin) {
        curr.setDate(curr.getDate() + 1);
        curr.setHours(sh, sm, 0, 0);
        step += 1;
        continue;
      }

      if (currMin < openMin) {
        curr.setHours(sh, sm, 0, 0);
        step += 1;
        continue;
      }

      if (hasLunch) {
        const lStart = lsh * 60 + lsm;
        const lEnd = leh * 60 + lem;

        // Se está dentro do almoço: avança para o término do almoço
        if (currMin >= lStart && currMin < lEnd) {
          curr.setHours(leh, lem, 0, 0);
          step += 1;
          continue;
        }

        // Período 1: Manhã (antes do almoço)
        if (currMin < lStart) {
          const avail = lStart - currMin;
          const take = Math.min(remainingMinutes, avail);
          curr = new Date(curr.getTime() + take * 60000);
          remainingMinutes -= take;
          step += take;
          if (curr.getHours() * 60 + curr.getMinutes() === lStart && remainingMinutes > 0) {
            curr.setHours(leh, lem, 0, 0);
          }
          continue;
        }

        // Período 2: Tarde (após o almoço)
        if (currMin >= lEnd && currMin < closeMin) {
          const avail = closeMin - currMin;
          const take = Math.min(remainingMinutes, avail);
          curr = new Date(curr.getTime() + take * 60000);
          remainingMinutes -= take;
          step += take;
          continue;
        }
      } else {
        const availToday = closeMin - currMin;
        const take = Math.min(remainingMinutes, availToday);
        curr = new Date(curr.getTime() + take * 60000);
        remainingMinutes -= take;
        step += take;
      }
    }
    return curr;
  }

  // --- INVENTÁRIO DE EQUIPAMENTOS (COM DEDUPLICAÇÃO POR NÚMERO DE SÉRIE) ---
  getEquipments() {
    return Array.isArray(this.state.equipment)
      ? [...this.state.equipment].sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt))
      : [];
  }

  getEquipmentById(id) {
    if (!id || !Array.isArray(this.state.equipment)) return null;
    return this.state.equipment.find((e) => e.id === id) || null;
  }

  getEquipmentBySerial(serial) {
    if (!serial || !Array.isArray(this.state.equipment)) return null;
    const clean = serial.trim().toUpperCase();
    return this.state.equipment.find((e) => (e.serialNumber || '').trim().toUpperCase() === clean) || null;
  }

  async addEquipment(equipData) {
    const cleanSerial = (equipData.serialNumber || '').trim().toUpperCase();
    const payload = {
      name: (equipData.name || '').trim(),
      type: (equipData.type || 'Desktop').trim(),
      serialNumber: cleanSerial,
      clientId: (equipData.clientId || '').trim(),
      userId: (equipData.userId || '').trim(),
      notes: (equipData.notes || '').trim()
    };

    if (this.sqliteConnected) {
      const res = await fetch('/api/equipment', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.equipment.find((e) => e.id === out.equipmentId) || this.state.equipment[0];
      }
    }

    if (!Array.isArray(this.state.equipment)) this.state.equipment = [];

    // Deduplicação no fallback local
    const existing = this.getEquipmentBySerial(cleanSerial);
    if (existing) {
      if (payload.name) existing.name = payload.name;
      if (payload.type) existing.type = payload.type;
      if (payload.clientId) existing.clientId = payload.clientId;
      if (payload.userId) existing.userId = payload.userId;
      if (payload.notes) existing.notes = payload.notes;
      this.saveLocalCache();
      return existing;
    }

    const newEquip = {
      id: 'eq-' + Date.now().toString(36),
      ...payload,
      createdAt: new Date().toISOString()
    };
    this.state.equipment.unshift(newEquip);
    this.saveLocalCache();
    return newEquip;
  }

  async updateEquipment(id, updates) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/equipment/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, ...updates })
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.equipment.find((e) => e.id === id);
      }
    }

    if (!Array.isArray(this.state.equipment)) return null;
    const idx = this.state.equipment.findIndex((e) => e.id === id);
    if (idx === -1) return null;
    this.state.equipment[idx] = { ...this.state.equipment[idx], ...updates };
    this.saveLocalCache();
    return this.state.equipment[idx];
  }

  async deleteEquipment(id) {
    if (this.sqliteConnected) {
      const res = await fetch(`/api/equipment/${id}`, { method: 'DELETE' });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }
    if (Array.isArray(this.state.equipment)) {
      this.state.equipment = this.state.equipment.filter((e) => e.id !== id);
    }
    this.saveLocalCache();
  }

  // --- CHAMADOS ---
  getTickets() {
    return [...this.state.tickets].sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt));
  }

  async addTicket(ticketData) {
    const userObj = this.state.users.find((u) => u.id === ticketData.userId);
    const resolvedClientId = ticketData.clientId || userObj?.clientId || '';

    const payload = {
      title: ticketData.title.trim(),
      description: ticketData.description.trim(),
      userId: ticketData.userId,
      clientId: resolvedClientId,
      equipmentId: (ticketData.equipmentId || '').trim(),
      newEquipment: ticketData.newEquipment || null,
      problemTypeId: ticketData.problemTypeId,
      slaHours: Number(ticketData.slaHours) || 4,
      firstResponseSlaHours: Number(ticketData.firstResponseSlaHours) || 1.0,
      priority: ticketData.priority || 'Média',
      technician: ticketData.technician?.trim() || 'Aguardando Direcionamento (Admin)'
    };

    if (this.sqliteConnected) {
      const res = await fetch('/api/tickets', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.tickets.find((t) => t.id === out.ticketId) || this.state.tickets[0];
      }
    }

    const now = new Date();
    let eqId = payload.equipmentId;
    if (payload.newEquipment && payload.newEquipment.serialNumber) {
      const addedEquip = await this.addEquipment(payload.newEquipment);
      if (addedEquip) eqId = addedEquip.id;
    }

    const dueAt = this.calculateBusinessDue(now, payload.slaHours);
    const firstResponseDueAt = this.calculateBusinessDue(now, payload.firstResponseSlaHours);
    const nextNum = 1001 + this.state.tickets.length;
    const isTechAssigned = payload.technician && !['', 'aguardando direcionamento (admin)', 'aguardando atribuição', 'não atribuído'].includes(payload.technician.toLowerCase().trim());

    const newTicket = {
      id: `CH-${nextNum}`,
      ...payload,
      equipmentId: eqId,
      status: 'Aberto',
      hoursSpent: 0,
      problemFound: '',
      servicePerformed: '',
      createdAt: now.toISOString(),
      assignedAt: isTechAssigned ? now.toISOString() : null,
      startedAt: null,
      firstResponseDueAt: firstResponseDueAt.toISOString(),
      firstRespondedAt: null,
      dueAt: dueAt.toISOString(),
      resolvedAt: null,
      notes: []
    };

    this.state.tickets.unshift(newTicket);
    this.saveLocalCache();
    return newTicket;
  }

  async updateTicket(id, updates) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/tickets/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, ...updates })
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.tickets.find((t) => t.id === id);
      }
    }

    const idx = this.state.tickets.findIndex((t) => t.id === id);
    if (idx === -1) return null;
    const current = this.state.tickets[idx];
    const updated = { ...current, ...updates };

    if (updates.slaHours !== undefined && Number(updates.slaHours) !== Number(current.slaHours)) {
      const createdDate = new Date(current.createdAt);
      updated.dueAt = this.calculateBusinessDue(createdDate, Number(updates.slaHours)).toISOString();
    }

    if (updates.technician && updates.technician !== current.technician && !['', 'aguardando direcionamento (admin)', 'aguardando atribuição', 'não atribuído'].includes(updates.technician.toLowerCase().trim())) {
      if (!updated.assignedAt) {
        updated.assignedAt = new Date().toISOString();
      }
    }

    if (updates.status === 'Em Atendimento' && !current.startedAt && !updated.startedAt) {
      updated.startedAt = new Date().toISOString();
      if (!updated.firstRespondedAt) {
        updated.firstRespondedAt = updated.startedAt;
      }
    }

    if (updates.status === 'Resolvido' && current.status !== 'Resolvido') {
      updated.resolvedAt = new Date().toISOString();
    } else if (updates.status && updates.status !== 'Resolvido') {
      updated.resolvedAt = null;
    }

    this.state.tickets[idx] = updated;

    // Alimenta automaticamente o Banco de Soluções quando o chamado é finalizado com Problema Encontrado / Serviço Realizado
    if (updated.status === 'Resolvido' && (updated.problemFound || updated.servicePerformed)) {
      if (!Array.isArray(this.state.solutions)) this.state.solutions = [];
      const existingIdx = this.state.solutions.findIndex((s) => s.ticketId === updated.id);
      const prevAtts = existingIdx >= 0 && Array.isArray(this.state.solutions[existingIdx].attachments)
        ? [...this.state.solutions[existingIdx].attachments]
        : [];
      const incomingAtts = Array.isArray(updates.solutionAttachments) ? updates.solutionAttachments : [];
      const mergedAtts = [...prevAtts, ...incomingAtts];

      const solRecord = {
        id: existingIdx >= 0 ? this.state.solutions[existingIdx].id : 'sol-' + Date.now().toString(36),
        ticketId: updated.id,
        problemTypeId: updated.problemTypeId || '',
        title: updated.title,
        problemFound: updated.problemFound || 'Não especificado',
        servicePerformed: updated.servicePerformed || 'Não especificado',
        technician: updated.technician || 'Equipe Técnica',
        hoursSpent: Number(updated.hoursSpent) || 0,
        attachments: mergedAtts,
        createdAt: updated.resolvedAt || new Date().toISOString()
      };
      if (existingIdx >= 0) {
        this.state.solutions[existingIdx] = solRecord;
      } else {
        this.state.solutions.unshift(solRecord);
      }
    }

    this.saveLocalCache();
    return updated;
  }

  // --- BANCO DE SOLUÇÕES (BASEADO NOS ATENDIMENTOS REALIZADOS + DOCUMENTAÇÃO PDF) ---
  getSolutions() {
    const list = Array.isArray(this.state.solutions)
      ? this.state.solutions.map((s) => ({
          ...s,
          attachments: Array.isArray(s.attachments) ? s.attachments : []
        }))
      : [];
    const byTicket = new Set(list.map((s) => s.ticketId).filter(Boolean));
    // Garante que qualquer chamado Resolvido com problema encontrado / serviço realizado apareça no Banco de Soluções
    (this.state.tickets || []).forEach((t) => {
      if (t.status === 'Resolvido' && (t.problemFound || t.servicePerformed) && !byTicket.has(t.id)) {
        list.push({
          id: 'sol-auto-' + t.id,
          ticketId: t.id,
          problemTypeId: t.problemTypeId || '',
          title: t.title,
          problemFound: t.problemFound || 'Não especificado',
          servicePerformed: t.servicePerformed || 'Não especificado',
          technician: t.technician || 'Equipe Técnica',
          hoursSpent: Number(t.hoursSpent) || 0,
          attachments: [],
          createdAt: t.resolvedAt || t.createdAt
        });
      }
    });
    return list.sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt));
  }

  async addSolution(solData) {
    const payload = {
      id: solData.id || '',
      ticketId: (solData.ticketId || '').trim(),
      problemTypeId: (solData.problemTypeId || '').trim(),
      title: (solData.title || '').trim(),
      problemFound: (solData.problemFound || '').trim(),
      servicePerformed: (solData.servicePerformed || '').trim(),
      technician: (solData.technician || 'Equipe Técnica').trim(),
      hoursSpent: Number(solData.hoursSpent) || 0,
      attachments: Array.isArray(solData.attachments) ? solData.attachments : []
    };

    if (!payload.title || !payload.problemFound || !payload.servicePerformed) {
      throw new Error('Preencha o Título, o Problema Encontrado e o Serviço Realizado.');
    }

    if (this.sqliteConnected) {
      const res = await fetch('/api/solutions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return this.state.solutions.find((s) => s.id === out.solutionId) || this.state.solutions[0];
      }
    }

    if (!Array.isArray(this.state.solutions)) this.state.solutions = [];
    const newSol = {
      ...payload,
      id: payload.id || 'sol-' + Date.now().toString(36),
      createdAt: new Date().toISOString()
    };
    this.state.solutions.unshift(newSol);
    this.saveLocalCache();
    return newSol;
  }

  async addSolutionAttachment(solutionId, attachment) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/solutions/attachments', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          solutionId,
          action: 'add',
          attachment
        })
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }

    if (!Array.isArray(this.state.solutions)) this.state.solutions = [];
    const idx = this.state.solutions.findIndex((s) => s.id === solutionId);
    if (idx >= 0) {
      if (!Array.isArray(this.state.solutions[idx].attachments)) {
        this.state.solutions[idx].attachments = [];
      }
      this.state.solutions[idx].attachments.push(attachment);
      this.saveLocalCache();
    }
  }

  async removeSolutionAttachment(solutionId, attachmentId) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/solutions/attachments', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          solutionId,
          action: 'remove',
          attachmentId
        })
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }

    if (!Array.isArray(this.state.solutions)) return;
    const idx = this.state.solutions.findIndex((s) => s.id === solutionId);
    if (idx >= 0 && Array.isArray(this.state.solutions[idx].attachments)) {
      this.state.solutions[idx].attachments = this.state.solutions[idx].attachments.filter(
        (a) => a.id !== attachmentId
      );
      this.saveLocalCache();
    }
  }

  async deleteSolution(id) {
    if (this.sqliteConnected) {
      const res = await fetch(`/api/solutions/${id}`, { method: 'DELETE' });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }
    this.state.solutions = (this.state.solutions || []).filter((s) => s.id !== id);
    this.saveLocalCache();
  }

  async addTicketNote(ticketId, author, text) {
    if (this.sqliteConnected) {
      const res = await fetch('/api/tickets/note', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ticketId, author, text })
      });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }

    const ticket = this.state.tickets.find((t) => t.id === ticketId);
    if (!ticket) return null;
    const note = {
      id: 'nt-' + Date.now().toString(36),
      author: author || 'Usuário',
      text: text.trim(),
      createdAt: new Date().toISOString()
    };
    ticket.notes.push(note);
    this.saveLocalCache();
    return note;
  }

  async deleteTicket(id) {
    if (this.sqliteConnected) {
      const res = await fetch(`/api/tickets/${id}`, { method: 'DELETE' });
      if (res.ok) {
        const out = await res.json();
        this.state = { ...this.state, ...out.state };
        this.saveLocalCache();
        return;
      }
    }
    this.state.tickets = this.state.tickets.filter((t) => t.id !== id);
    this.saveLocalCache();
  }

  applyServerState(serverState) {
    if (!serverState) return;
    this.state = {
      ...this.state,
      ...serverState,
      contract: { ...this.state.contract, ...(serverState.contract || {}) },
      networkRouters: serverState.networkRouters || this.state.networkRouters || [],
      networkAlerts: serverState.networkAlerts || this.state.networkAlerts || []
    };
    this.saveLocalCache();
  }

  // ==========================================
  // MONITORAMENTO DE REDE MIKROTIK (ADMIN)
  // ==========================================
  getNetworkRouters() {
    return this.state.networkRouters || [];
  }

  getNetworkRouterById(id) {
    return (this.state.networkRouters || []).find((r) => r.id === id) || null;
  }

  getNetworkAlerts() {
    return this.state.networkAlerts || [];
  }

  async addNetworkRouter(routerData) {
    const res = await fetch('/api/network/routers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(routerData)
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || 'Erro ao cadastrar MikroTik.');
    }
    this.applyServerState(data.state);
    return data;
  }

  async updateNetworkRouter(id, updates) {
    const res = await fetch('/api/network/routers/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, ...updates })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || 'Erro ao atualizar MikroTik.');
    }
    this.applyServerState(data.state);
    return data;
  }

  async deleteNetworkRouter(id) {
    const res = await fetch(`/api/network-routers/${encodeURIComponent(id)}`, {
      method: 'DELETE'
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || 'Erro ao remover MikroTik.');
    }
    this.applyServerState(data.state);
    return data;
  }

  async checkNetworkRouter(routerId = 'all') {
    const res = await fetch('/api/network/routers/check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ routerId })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || 'Erro ao verificar status do MikroTik.');
    }
    this.applyServerState(data.state);
    return data;
  }

  async discoverMikroTikInterfaces(payload) {
    const res = await fetch('/api/network/routers/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    return await res.json();
  }

  async pingFromRouter(payload) {
    const res = await fetch('/api/network/routers/ping', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    return await res.json();
  }

  async simulateNetworkEvent(routerId, type) {
    const res = await fetch('/api/network/routers/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ routerId, type })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || 'Erro ao simular evento de rede.');
    }
    this.applyServerState(data.state);
    return data;
  }

  async acknowledgeNetworkAlerts(payload) {
    const res = await fetch('/api/network/alerts/ack', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || 'Erro ao atualizar alertas de rede.');
    }
    this.applyServerState(data.state);
    return data;
  }

  getPostgresSchemaSQL() {
    return `-- Schema SQL pronto para Supabase / PostgreSQL (Multi-Clientes + Hierarquia + Banco de Soluções + PDFs)
CREATE TABLE clients (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  cnpj TEXT,
  contract_number TEXT,
  plan_type TEXT DEFAULT 'Contrato Fixo Mensal',
  monthly_hours_quota NUMERIC DEFAULT 0,
  sla_target_percent NUMERIC DEFAULT 95,
  manager_name TEXT,
  phone TEXT,
  status TEXT DEFAULT 'Ativo',
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE users (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  password TEXT NOT NULL,
  phone TEXT,
  department TEXT NOT NULL,
  role TEXT,
  access_role TEXT NOT NULL DEFAULT 'USER',
  client_id TEXT REFERENCES clients(id) ON DELETE SET NULL,
  is_vip BOOLEAN DEFAULT FALSE,
  is_blocked BOOLEAN DEFAULT FALSE,
  must_change_password BOOLEAN DEFAULT TRUE,
  avatar TEXT,
  theme_color TEXT DEFAULT 'indigo',
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE problem_types (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  category TEXT NOT NULL,
  default_sla_hours NUMERIC NOT NULL DEFAULT 4,
  priority TEXT NOT NULL DEFAULT 'Média',
  description TEXT
);

CREATE TABLE tickets (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
  client_id TEXT REFERENCES clients(id) ON DELETE SET NULL,
  problem_type_id TEXT REFERENCES problem_types(id) ON DELETE RESTRICT,
  sla_hours NUMERIC NOT NULL,
  priority TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Aberto',
  technician TEXT,
  hours_spent NUMERIC DEFAULT 0,
  problem_found TEXT DEFAULT '',
  service_performed TEXT DEFAULT '',
  created_at TIMESTAMPTZ DEFAULT NOW(),
  assigned_at TIMESTAMPTZ,
  started_at TIMESTAMPTZ,
  due_at TIMESTAMPTZ NOT NULL,
  resolved_at TIMESTAMPTZ,
  notes JSONB DEFAULT '[]'::jsonb
);

CREATE TABLE solutions (
  id TEXT PRIMARY KEY,
  ticket_id TEXT,
  problem_type_id TEXT REFERENCES problem_types(id) ON DELETE SET NULL,
  title TEXT NOT NULL,
  problem_found TEXT NOT NULL,
  service_performed TEXT NOT NULL,
  technician TEXT,
  hours_spent NUMERIC DEFAULT 0,
  attachments JSONB DEFAULT '[]'::jsonb,
  created_at TIMESTAMPTZ DEFAULT NOW()
);`;
  }
}

window.db = new DatabaseService();

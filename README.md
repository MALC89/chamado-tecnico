# 🛠️ ServiceDesk Pro — Sistema de Chamados Técnicos, SLA & Banco de Soluções

![Versão](https://img.shields.io/badge/versão-v2.2.1-4f46e5)
![Backend](https://img.shields.io/badge/Python_3-SQLite_WAL-10b981)
![WhatsApp](https://img.shields.io/badge/WhatsApp-Notificações_Automáticas-25D366)
![MikroTik](https://img.shields.io/badge/MikroTik-Rede_&_Segurança-dc2626)
![Licença](https://img.shields.io/badge/uso-Corporativo_/_Contratos_Fixos-f59e0b)

Sistema web completo de **Gestão de Chamados Técnicos (Help Desk / Service Desk)**, **Monitoramento de Rede & Segurança MikroTik (Multi-WAN + Detecção de Ataques)**, **Notificações Automáticas no WhatsApp para Celular de Técnicos, Clientes e Admin**, **Inventário de Equipamentos & Ativos de TI com Deduplicação**, **Controle de SLA em Horário de Expediente & Pausa de Almoço**, **Correlação Automática de Soluções**, **Gestão de Múltiplos Clientes de Contrato Fixo**, **Aceite e Histórico de Início de Atendimento** e **Banco de Soluções com Documentação em PDF**.

---

## ✨ Principais Funcionalidades

### 0. Monitoramento de Rede, Links WAN & Segurança MikroTik (Exclusivo Administrador)
- **Acesso Direto ao MikroTik por IP**: Cadastro de roteadores MikroTik (por IP público, VPN ou DDNS) com acesso em 1 clique ao **WebFig** no navegador, cópia rápida do endereço **Winbox** (`IP:Porta`) e conexão direta via **RouterOS v7 REST API (HTTP/HTTPS)**, **RouterOS Binary API (v6 e v7 — Portas 8728/8729)** ou **Ping/TCP**.
- **Monitoramento de Internet & Failover Multi-WAN (Link 1, Link 2, ...)**:
  - Acompanha em tempo real se há internet ativa, latência (ms), tráfego estimado (Mbps) e status individual de cada interface/link WAN (`ether1`, `ether2`, `pppoe-out1`, etc.).
  - **Auto-descoberta de interfaces**: Conecta no MikroTik e lista automaticamente todas as interfaces disponíveis.
  - **Alertas de Queda e Retorno**: Avisa imediatamente no painel (banner + badge pulsante) e no **WhatsApp do Administrador** exatamente qual link caiu (ex: *Link 1 caiu, Failover ativo pelo Link 2* ou *Sem Internet*) e quando o link normalizar.
- **Monitoramento de Ataques & Segurança do Firewall**:
  - **Força Bruta (Brute-Force)**: Lê os logs do RouterOS detectando tentativas repetidas de invasão em SSH, Winbox, API, Telnet e FTP com extração do IP atacante.
  - **Port Scan & Blacklists**: Monitora Address-Lists de bloqueio (`port_scanners`, `brute_force_blacklist`, `ddos_attackers`, etc.).
  - **DDoS / SYN Flood & Anomalias**: Acompanha picos de pacotes descartados (drops delta no firewall), conexões simultâneas e sobrecarga de CPU, alertando imediatamente no painel e no WhatsApp.
  - **Script de Proteção Pronto**: Modal integrado com script RouterOS pronto para copiar e colar no terminal do MikroTik (usuário `monitor` somente leitura + regras anti-PortScan, anti-BruteForce e anti-SYN Flood).
  - **Diagnóstico Ping ao Vivo & Simulador de Alertas**: Teste ping para `8.8.8.8` / `1.1.1.1` diretamente pelo MikroTik e simule quedas/ataques para validar os alertas no celular.

### 1. Notificações Automáticas via WhatsApp (Celular de Técnico, Solicitante e Admin)
- **Disparos em Tempo Real no Celular**: Mantém todos informados instantaneamente via WhatsApp sem precisar recarregar o sistema ou verificar e-mails:
  - **Técnico**: Recebe mensagem instantânea assim que um chamado for atribuído/direcionado a ele, contendo número do protocolo, cliente, solicitante, prioridade, equipamento e link direto para aceite.
  - **Solicitante / Cliente**: Recebe confirmação com protocolo na abertura do chamado, notificação quando o técnico inicia o atendimento presencial/remoto e laudo técnico detalhado no fechamento (problema encontrado + solução aplicada).
  - **Administrador**: Notificado a cada novo chamado aberto na Central de Triagem para rápida distribuição e monitoramento.
- **Suporte Multi-Gateway**: Compatível com qualquer servidor WhatsApp Gateway HTTP (Evolution API, Z-API, Baileys ou Webhook próprio).
- **Formatação Inteligente de Telefones**: Normalização automática de números com ou sem nono dígito e inclusão automática de DDI (`+55`).
- **Disparos em Segundo Plano (Non-Blocking)**: Execução assíncrona multithreaded no backend (`server.py`), garantindo resposta instantânea na interface gráfica.
- **Painel de Configurações & Teste de Disparo**: Ativação por chaves toggle, customização de URL da API, token e botão **"Testar Disparo no Celular"** para validação imediata.

### 1. Inventário de Equipamentos & Gestão de Ativos de TI
- **Catálogo Completo de Ativos**: Cadastro e gestão de Desktops, Notebooks, Servidores, Impressoras, Equipamentos de Rede (Switches/Roteadores), Nobreaks e Monitores.
- **Deduplicação Automática por Número de Série / Service Tag**: Impede cadastros duplicados. Se um número de série já existente for inserido em um novo chamado ou no inventário, o sistema reutiliza e atualiza o mesmo ativo automaticamente.
- **Histórico Completo por Equipamento**: Linha do tempo de todas as manutenções e chamados técnicos já realizados para cada máquina, facilitando diagnósticos recorrentes e auditorias de parque tecnológico.
- **Filtros e Indicadores KPIs**: Visão rápida de ativos totais, estações de trabalho, infraestrutura de rede/servidores e equipamentos com chamados abertos em manutenção.

### 2. Associação de Equipamentos ao Chamado & Correlação Automática de Soluções
- **Seleção ou Cadastro Rápido**: No formulário de abertura de chamado, o solicitante ou técnico pode escolher um equipamento existente ou cadastrar um novo informando apenas Tipo, Nome/Modelo e Número de Série.
- **Fim da Busca Manual no Chamado**: Remoção da caixa de busca manual dentro do modal de atendimento.
- **Correlação Inteligente Automática**: Ao abrir os detalhes do chamado, o sistema correlaciona e exibe automaticamente:
  - Soluções anteriores cadastradas no Banco de Soluções para a mesma categoria de problema.
  - Histórico de manutenções já executadas na mesma máquina/equipamento.
  - Botão de aplicação em 1 clique para preencher o laudo técnico com base no histórico comprovado.

### 3. Horário de Atendimento, Expediente Comercial & Pausa no Intervalo de Almoço
- **Configuração de Expediente**: Definição flexível do horário comercial (ex: 08:00 às 18:00) e dias úteis de atendimento (Segunda a Sexta-feira).
- **Pausa Automática no Horário de Almoço**: Opção de definir o intervalo de almoço da equipe técnica (ex: 12:00 às 13:00). Durante esse período, o cronômetro do SLA fica **congelado**, não consumindo o tempo acordado em contrato.
  - Exemplo prático: chamado aberto às 11:45 com SLA de 1h vence às 13:45 (15 min antes das 12h + pausa das 12h às 13h + 45 min após o almoço).
  - Chamados abertos durante o almoço (ex: 12:30) iniciam a contagem apenas no retorno (às 13:00).
- **SLA Não Corre Fora do Expediente**: O relógio de SLA pausa automaticamente fora do horário comercial (noites, madrugadas e finais de semana).
- **SLA Duplo (1ª Resposta vs Resolução Final)**:
  - **SLA de Primeira Resposta**: Prazo útil até o técnico aceitar/iniciar o chamado ou registrar a primeira nota técnica de posicionamento ao solicitante.
  - **SLA de Resolução**: Prazo útil total para encerramento do chamado com o laudo do serviço realizado.

### 4. Gestão de Múltiplos Clientes de Contrato Fixo
- Cadastro ilimitado de empresas clientes com CNPJ, número do contrato, gestor responsável, franquia mensal de horas e meta contratual de SLA (%).
- Acompanhamento automático do consumo da franquia mensal de horas por cliente.
- Vínculo direto de usuários solicitantes ao respectivo contrato fixo.

### 5. Hierarquia de Acesso em 3 Níveis (`ADMIN`, `TECH`, `USER`)
- **Administrador (`ADMIN`)**:
  - Recebe todos os chamados abertos na **Central de Triagem** para direcionar a um técnico ou assumir o atendimento diretamente (**"Atender Eu Mesmo"**).
  - Ao direcionar o chamado para um técnico, o status **permanece como `Aberto`** e registra o momento exato em que o técnico recebeu no sistema (`assignedAt`).
  - Edição completa de qualquer chamado (solicitante, contrato, tipo de problema, prazos de SLA, título e descrição).
  - Gerenciamento completo de usuários e inventário de equipamentos.
  - **Relatório Gerencial Completo** (visão consolidada ou filtrada por cliente de contrato).
- **Técnico de Suporte (`TECH`)**:
  - Visualiza os chamados direcionados a ele com status `Aberto • ⏳ Aguardando Aceite`.
  - **Aceite & Início de Atendimento**: Botão em destaque **`▶️ Aceitar Chamado & Iniciar Atendimento`** (na lista e no modal) que registra a data/hora oficial de início (`startedAt`), muda o status para `Em Atendimento` e gera o registro histórico.
  - Aponta horas trabalhadas, registra o **Problema Encontrado** e o **Serviço Realizado**, finaliza chamados e alimenta/consulta o **Banco de Soluções**.
  - Acessa seu **Relatório de Desempenho Técnico & Cumprimento de SLA**.
- **Usuário Comum / Solicitante (`USER`)**:
  - Abre chamados técnicos com cálculo automático do prazo de SLA útil conforme o catálogo contratual.
  - Acompanha em tempo real a linha do tempo de 4 etapas: Abertura (`createdAt`), Recebido (`assignedAt`), Início do Atendimento (`startedAt`) e Resolução (`resolvedAt`).
  - Acessa seu **Relatório Individual de Chamados**.

### 6. Segurança & Personalização Visual
- **Tela de Login Segura**: Remoção do reset público de senhas na tela de login; o desbloqueio/redefinição de senha é exclusivo do perfil Administrador dentro do painel seguro.
- **Troca de Senha Obrigatória no 1º Acesso**: Todo novo usuário (ou usuário cuja senha foi redefinida/desbloqueada pelo Administrador) é direcionado automaticamente para cadastrar uma senha pessoal no primeiro login.
- **Identidade Visual Customizável**: Upload da logo da sua empresa de TI/Suporte exibida na tela de login e no menu lateral.
- **Modo Escuro (Dark Mode) & Modo Claro**: Alternância rápida entre Modo Escuro e Modo Claro no cabeçalho superior, na tela de login e na aba *Configurações & Perfil*, com persistência automática no navegador e combinação livre com qualquer uma das 7 cores de destaque.
- **Perfil do Usuário**: Todos os perfis podem alterar sua foto de perfil, trocar a senha e escolher entre **7 temas de cores** (*Índigo, Azul Oceano, Esmeralda, Roxo Real, Rubi, Laranja Âmbar e Grafite*).

### 7. Finalização Técnica & Banco de Soluções com PDF
- **Laudo de Finalização no Atendimento**: Campos dedicados para **Problema Encontrado (Diagnóstico Técnico)** e **Serviço Realizado (Solução Aplicada)**, além do botão **"Finalizar Chamado & Salvar Solução"**.
- **Banco de Soluções Automático e Manual**:
  - Alimentado automaticamente a cada chamado finalizado (vinculado ao protocolo `CH-...`, categoria do problema, técnico e horas).
  - **Documentação de Apoio em PDF**: Upload, listagem, download e visualizador integrado de arquivos `.pdf` (manuais, diagramas, topologias e procedimentos operacionais) em cada solução.

---

## 🗂️ Estrutura de Arquivos

```text
├── index.html              # Interface completa (Login, Chamados, Relatórios, Banco de Soluções, Usuários, SLA, Contratos e Perfil)
├── styles.css              # Estilos customizados, temas de cores (CSS Variables) e layout de impressão
├── db.js                   # Camada de sincronização de dados (API REST + fallback local) e gerador de schema SQL
├── app.js                  # Lógica de negócio, cálculo de SLA em tempo real, hierarquia, Banco de Soluções e leitor de PDF
├── server.py               # Servidor HTTP Multi-Thread em Python 3 + Banco de Dados Relacional SQLite (database.db em modo WAL)
├── mikrotik_monitor.py     # Cliente MikroTik (REST API v7, Binary API v6/v7, Ping/TCP) e motor de detecção de quedas e ataques
├── database.db             # Banco de dados SQLite relacional (contract, clients, users, problem_types, tickets, solutions)
├── install-vps.sh          # Script de instalação automática para VPS Linux (Ubuntu/Debian) com systemd
├── configurar-dominio.sh   # Script automático para configurar domínio próprio + certificado HTTPS (Caddy) na VPS
├── Dockerfile              # Imagem Docker oficial para deploy em containers
├── docker-compose.yml      # Orquestração Docker Compose com volume persistente para o SQLite
├── render.yaml             # Blueprint para deploy na nuvem Render.com
├── railway.json            # Configuração para deploy na nuvem Railway.app
└── VERSION                 # Arquivo de controle de versão SemVer
```

---

## 🚀 Como Executar

### 1. Rodar Localmente (Mac / Linux / Windows)
```bash
python3 server.py
```
Acesse no navegador: **`http://localhost:8080`**
- **Login Administrador Inicial**: Usuário `admin` | Senha `admin123`

### 2. Instalar em uma VPS Linux (Ubuntu / Debian)
Conecte na sua VPS via SSH e execute:
```bash
git clone https://github.com/MALC89/chamado-tecnico.git /opt/chamado-tecnico && cd /opt/chamado-tecnico && sudo bash install-vps.sh
```

### 3. Atualizar a VPS com Nova Versão do GitHub
Sempre que houver nova atualização no GitHub, execute na VPS (mantém o banco `database.db` intacto):
```bash
cd /opt/chamado-tecnico && git pull origin main && sudo systemctl restart chamado-tecnico
```

### 4. Configurar Domínio Próprio + HTTPS Grátis na VPS
Após apontar um registro DNS Tipo `A` para o IP da sua VPS:
```bash
cd /opt/chamado-tecnico && git pull origin main && sudo bash configurar-dominio.sh chamados.mascti.com.br
```

---

## 📦 Histórico de Versionamento (Changelog)

| Versão | Data | Descrição das Entregas |
| :--- | :--- | :--- |
| **`v2.2.1`** | Dez/2026 | **Correção de Abertura do Modal MikroTik & Anti-Cache Definitivo**: Cabeçalhos `Cache-Control: no-store` no servidor (`server.py`) e versionamento `?v=2.2.1` nos scripts/CSS para evitar cache antigo de `app.js`/`db.js` após atualizações na VPS; proteções defensivas na abertura do modal de cadastro do MikroTik e fechamento ao clicar no fundo. |
| **`v2.2.0`** | Dez/2026 | **Módulo de Monitoramento de Rede & Segurança MikroTik (Admin)**: Acesso direto ao MikroTik por IP (WebFig/Winbox), integração nativa RouterOS v7 REST API e RouterOS v6/v7 Binary API (8728/8729) sem dependências externas; monitoramento contínuo em segundo plano de Internet e múltiplos links WAN (Link 1, Link 2 / Failover) com alerta exato de queda e retorno; detector de ataques (Brute-Force SSH/Winbox, Port Scan, Blacklists, DDoS/Flood e drops de firewall) com alertas em tempo real no painel e no WhatsApp do Administrador; diagnóstico Ping ao vivo, simulador de alertas e script RouterOS pronto para copiar. |
| **`v2.1.0`** | Nov/2026 | **Notificações Automáticas no WhatsApp para Celular de Técnicos, Solicitantes e Admin**: Disparos de mensagens instantâneas via WhatsApp em tempo real sem travar a interface (threads assíncronas em segundo plano); notificação para o Técnico com detalhes do chamado ao ser designado; notificação para o Solicitante na abertura com protocolo, início e conclusão com laudo técnico; notificação para o Admin a cada novo chamado; painel de configuração da API/Webhook, instância, chave e botão interativo de teste de disparo. |
| **`v2.0.0`** | Nov/2026 | **Modo Escuro Completo (Dark Mode)**: Alternância em 1 clique entre Modo Escuro (`🌙`) e Modo Claro (`☀️`) na barra superior, na tela de login e na aba *Configurações & Perfil*; paleta escura de alto contraste para tabelas, modais, formulários, cards e badges; persistência automática da preferência do usuário e compatibilidade total com os 7 temas de cores. |
| **`v1.9.0`** | Nov/2026 | **Pausa de Almoço no SLA & Jornada Líquida Diária**: Configuração de intervalo de almoço técnico (ex: 12:00 às 13:00) com congelamento do cronômetro de SLA durante o almoço; novo controle toggle na aba Configurações & Contrato; badges informativos em tempo real no topo e nos chamados; cálculo automático de jornada útil líquida diária; prevenção contra estouro de chamados abertos antes ou durante o almoço. |
| **`v1.8.1`** | Nov/2026 | **Correção de Carregamento do Inventário, Painel Interativo de Expediente & SLA Noturno**: Correção crítica de sintaxe que impedia abertura do modal de equipamentos e navegação; painel interativo de horários com 4 presets (Comercial, Flex, Estendido, Plantão 24/7); seletores toggle de dias da semana (Seg a Dom); simulador interativo de abertura fora do expediente garantindo que chamados abertos à noite não estourem o SLA; indicador em tempo real de status do suporte no topo; atalho para o inventário dentro do novo chamado. |
| **`v1.8.0`** | Nov/2026 | **Inventário de Equipamentos, Correlação Automática de Soluções, Expediente Comercial & SLA Duplo**: Gestão de ativos com deduplicação por número de série/Service Tag; associação de equipamentos no chamado; correlação automática de soluções e manutenções anteriores no atendimento; configuração de horário de expediente com pausa do SLA fora do horário comercial e finais de semana; SLA de 1ª Resposta vs Resolução. |
| **`v1.7.0`** | Out/2026 | **Aceite do Técnico, Início de Atendimento & Segurança de Login**: Chamados direcionados mantêm status `Aberto` até aceite do técnico; novo botão e painel `Iniciar Atendimento`; registro dos timestamps `assignedAt` e `startedAt` com linha do tempo de 4 etapas; remoção do reset público de senhas na tela de login (apenas Administrador no painel). |
| **`v1.6.0`** | Out/2026 | **Sincronização Automática em Tempo Real (Live Sync)**: Atualização automática sem recarregar a página (`F5`) quando o Admin direciona chamados para o Técnico, quando novos chamados são abertos e quando o Técnico finaliza/atualiza o chamado (sincronizando na hora a tela do Admin e do Solicitante). |
| **`v1.5.0`** | Out/2026 | **Documentação de Apoio em PDF no Banco de Soluções**: Upload de múltiplos arquivos PDF no Banco de Soluções e na finalização do chamado, leitor de PDF integrado em modal, download e versionamento completo do repositório. |
| **`v1.4.0`** | Out/2026 | **Finalização Técnica & Banco de Soluções**: Campos obrigatórios de *Problema Encontrado* e *Serviço Realizado* ao encerrar chamados, botão *Finalizar Chamado & Salvar Solução*, aba *Banco de Soluções* e reaproveitamento de soluções em 1 clique. |
| **`v1.3.0`** | Out/2026 | **Multi-Contratos & Senha Obrigatória no 1º Acesso**: Cadastro de múltiplos clientes de contrato fixo, vínculo de contrato no cadastro de usuários, troca de senha obrigatória no primeiro acesso e botão de desbloquear/resetar senha pelo Admin. |
| **`v1.2.0`** | Out/2026 | **Hierarquia em 3 Níveis, Triagem do Admin & Temas**: Perfis `ADMIN`, `TECH` e `USER` com relatórios dedicados, central de direcionamento do Admin, edição completa de chamados, foto de perfil e 7 temas de cores. |
| **`v1.1.0`** | Out/2026 | **Identidade Visual & Tela de Login Corporativa**: Tela de login limpa sem exposição de senhas e suporte a upload de logotipo da empresa. |
| **`v1.0.0`** | Out/2026 | **Lançamento Inicial**: Abertura de chamados técnicos, catálogo de problemas com SLA automático e persistência relacional em SQLite (`database.db`). |

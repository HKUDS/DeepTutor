"""Small runtime i18n helper for backend-facing user messages."""

from __future__ import annotations

from typing import Any


def _parse_language(language: str | None) -> str:
    raw = (language or "en").strip().lower()
    normalized = raw.replace("_", "-")
    if normalized in {
        "zh-tw",
        "zh-hk",
        "zh-mo",
        "traditional chinese",
        "繁體中文",
        "繁体中文",
    } or normalized.startswith("zh-hant"):
        return "zh-tw"
    if raw.startswith("zh") or raw in {"cn", "chinese"}:
        return "zh"
    if raw.startswith("pt") or raw in {"pt-br", "portuguese", "português"}:
        return "pt"
    if raw.startswith("fr") or raw in {"french", "francais", "français"}:
        return "fr"
    if raw.replace("_", "-").split("-", 1)[0] == "tr" or raw in {"turkish", "türkçe"}:
        return "tr"
    if raw.replace("_", "-").split("-", 1)[0] == "it" or raw in {"italian", "italiano"}:
        return "it"
    if raw.replace("_", "-").split("-", 1)[0] == "hu" or raw in {"hungarian", "magyar"}:
        return "hu"
    if raw.replace("_", "-").split("-", 1)[0] == "ru" or raw in {"russian", "русский"}:
        return "ru"
    if raw.replace("_", "-").split("-", 1)[0] == "es" or raw in {"spanish", "español", "espanol"}:
        return "es"
    return "en"


_MESSAGES: dict[str, dict[str, str]] = {
    "it": {
        "api.content_required": "Il contenuto è obbligatorio",
        "api.invalid_channels_config": "Configurazione dei canali non valida",
        "api.partner_already_exists": "Il partner '{name}' esiste già",
        "api.partner_not_found": "Partner non trovato",
        "api.partner_not_found_or_not_running": "Partner non trovato o non in esecuzione",
        "api.partner_not_running": "Il partner non è in esecuzione",
        "api.partner_stopped_start_required": (
            "Il partner è arrestato. Avvialo prima di iniziare a chattare."
        ),
        "api.persona_already_exists": "La persona esiste già: {name}",
        "api.persona_name_required": "Il nome della persona è obbligatorio",
        "api.persona_not_found": "Persona non trovata: {name}",
        "api.soul_already_exists": "La personalità '{name}' esiste già",
        "api.soul_content_empty": "Il contenuto personalizzato della personalità è vuoto",
        "api.soul_library_not_found": "Personalità '{name}' non trovata nella libreria",
        "api.soul_not_found": "Personalità non trovata",
        "api.tool_not_found": "Strumento '{name}' non trovato",
        "cli_apps.abi_mismatch": (
            "L’applicazione CLI {app!r} è stata installata per {installed}, ma questo runtime "
            "usa {current}. Un amministratore deve reinstallare l’applicazione."
        ),
        "cli_apps.args_required": (
            "{tool} richiede un array 'args' — un argomento della riga di comando per elemento."
        ),
        "cli_apps.entry_admin_only": (
            "Le applicazioni CLI vengono installate da un amministratore; chiedi al tuo "
            "amministratore di aggiungere questa applicazione."
        ),
        "cli_apps.install_in_progress": "Questa applicazione è già in fase di installazione.",
        "cli_apps.not_in_catalog": "Nessuna applicazione CLI denominata {id!r} nel catalogo.",
        "cli_apps.not_installed": (
            "L’applicazione CLI {app!r} non è più installata in questa distribuzione."
        ),
        "cli_apps.still_running": "{app} è ancora in esecuzione ({seconds} s)",
        "mcp.configure_command_or_url": ("Server {name!r}: configura un comando (stdio) o un URL."),
        "mcp.configure_before_testing": (
            "Configura un comando (stdio) o un URL prima di eseguire il test."
        ),
        "mcp.server_error": "Server {name!r}: {error}",
        "mcp.server_missing": "Nessun server denominato {name!r} nel tuo elenco.",
        "mcp.not_oauth": ("Questo server non utilizza OAuth; fornisci invece una credenziale."),
        "mcp.oauth_callback_incomplete": "La risposta di autorizzazione era incompleta.",
        "mcp.oauth_callback_unknown": (
            "Questa autorizzazione è scaduta o è già stata completata. Riavvia la procedura."
        ),
        "mcp.oauth_done": "Autorizzazione completata. Puoi chiudere questa scheda.",
        "mcp.oauth_failed": "Autorizzazione non riuscita.",
        "mcp.catalog_entry_missing": "Nessun servizio MCP denominato {id!r} nel catalogo.",
        "mcp.entry_admin_only": (
            "Questo servizio viene eseguito come comando locale e può essere aggiunto solo "
            "da un amministratore."
        ),
        "mcp.tool_not_available": (
            "Questo strumento non è disponibile in questa chat. Possono essere chiamati solo gli "
            "strumenti elencati nel prompt."
        ),
        "sandbox.command_blocked": (
            "Errore: comando bloccato dalla protezione di sicurezza (pattern pericoloso)."
        ),
        "sandbox.disabled_for_account": "L’esecuzione del codice è disabilitata per il tuo account.",
        "sandbox.no_backend": "Nessun backend sandbox disponibile",
        "background.limit_reached": "Questa conversazione ha già {limit} attività in background in esecuzione.",
        "background.limit_continue": "Questa conversazione ha già {limit} attività in background in esecuzione. Si continua in questa conversazione.",
        "background.moved": "Spostato in background. Puoi continuare a chattare mentre l’attività è in esecuzione.",
        "background.confirm_needed": "La ricerca approfondita deve essere confermata prima di iniziare.",
        "background.only_modes": "Il lavoro in background è disponibile solo per ricerca approfondita, visualizzazione e generazione di quiz.",
        "background.nested_forbidden": "Una conversazione in background non può avviare un’altra attività in background.",
        "background.already_running": "Questa attività in background è già in esecuzione.",
        "background.not_found": "Attività in background non trovata",
        "background.title": "Attività in background: {name}",
        "background.status.completed": "{name} completata",
        "background.status.cancelled": "{name} annullata",
        "background.status.failed": "{name} non riuscita",
        "capability.deep_research": "Ricerca approfondita",
        "capability.visualize": "Visualizza",
        "capability.deep_question": "Generazione quiz",
        "capability.deep_solve": "Risolvi",
        "capability.ask_questions": "Fai domande",
        "capability.video_lesson": "Videolezione",
        "capability.math_animator": "Animazione matematica",
        "capability.audio_overview": "Panoramica audio",
    },
    "tr": {
        "api.content_required": "İçerik gereklidir",
        "api.invalid_channels_config": "Geçersiz kanal yapılandırması",
        "api.partner_already_exists": "'{name}' adlı partner zaten var",
        "api.partner_not_found": "Partner bulunamadı",
        "api.partner_not_found_or_not_running": "Partner bulunamadı veya çalışmıyor",
        "api.partner_not_running": "Partner çalışmıyor",
        "api.partner_stopped_start_required": "Partner durdurulmuş. Sohbete başlamadan önce başlatın.",
        "api.persona_already_exists": "Kişilik zaten var: {name}",
        "api.persona_name_required": "Kişilik adı gereklidir",
        "api.persona_not_found": "Kişilik bulunamadı: {name}",
        "api.soul_already_exists": "'{name}' adlı kişilik zaten var",
        "api.soul_content_empty": "Özel kişilik içeriği boş",
        "api.soul_library_not_found": "'{name}' adlı kişilik kitaplıkta bulunamadı",
        "api.soul_not_found": "Kişilik bulunamadı",
        "api.tool_not_found": "'{name}' aracı bulunamadı",
        "cli_apps.abi_mismatch": "{app!r} CLI uygulaması {installed} için kurulmuş, ancak bu çalışma zamanı {current} kullanıyor. Bir yöneticinin uygulamayı yeniden kurması gerekiyor.",
        "cli_apps.args_required": "{tool} bir 'args' dizisi gerektirir — her öğede bir komut satırı argümanı olmalıdır.",
        "cli_apps.entry_admin_only": "CLI uygulamalarını bir yönetici kurar; bu uygulamayı eklemesini yöneticinizden isteyin.",
        "cli_apps.install_in_progress": "Bu uygulama zaten kuruluyor.",
        "cli_apps.not_in_catalog": "Katalogda {id!r} adlı CLI uygulaması yok.",
        "cli_apps.not_installed": "{app!r} CLI uygulaması artık bu dağıtımda kurulu değil.",
        "cli_apps.still_running": "{app} hâlâ çalışıyor ({seconds} sn)",
        "mcp.configure_command_or_url": "{name!r} sunucusu: bir komut (stdio) veya URL yapılandırın.",
        "mcp.configure_before_testing": "Test etmeden önce bir komut (stdio) veya URL yapılandırın.",
        "mcp.server_error": "{name!r} sunucusu: {error}",
        "mcp.server_missing": "Listenizde {name!r} adlı sunucu yok.",
        "mcp.not_oauth": "Bu sunucu OAuth kullanmıyor; bunun yerine kimlik bilgisi girin.",
        "mcp.oauth_callback_incomplete": "Yetkilendirme yanıtı eksikti.",
        "mcp.oauth_callback_unknown": "Bu yetkilendirmenin süresi dolmuş veya zaten tamamlanmış. Yeniden başlatın.",
        "mcp.oauth_done": "Yetkilendirme tamamlandı. Bu sekmeyi kapatabilirsiniz.",
        "mcp.oauth_failed": "Yetkilendirme başarısız oldu.",
        "mcp.catalog_entry_missing": "Katalogda {id!r} adlı MCP hizmeti yok.",
        "mcp.entry_admin_only": "Bu hizmet yerel bir komut olarak çalışır ve yalnızca bir yönetici tarafından eklenebilir.",
        "mcp.tool_not_available": "Bu araç bu sohbette kullanılamıyor. Yalnızca prompt içinde listelenen araçlar çağrılabilir.",
        "sandbox.command_blocked": "Hata: komut güvenlik denetimi tarafından engellendi (tehlikeli kalıp).",
        "sandbox.disabled_for_account": "Hesabınız için kod çalıştırma devre dışı bırakılmış.",
        "sandbox.no_backend": "Kullanılabilir sandbox arka ucu yok",
        "background.limit_reached": "Bu konuşmada zaten {limit} arka plan görevi çalışıyor.",
        "background.limit_continue": "Bu konuşmada zaten {limit} arka plan görevi çalışıyor. Bu konuşmada devam ediliyor.",
        "background.moved": "Arka plana alındı. Bu görev çalışırken sohbete devam edebilirsiniz.",
        "background.confirm_needed": "Derin araştırma başlamadan önce onay gerekir.",
        "background.only_modes": "Arka plan çalışması yalnızca Derin araştırma, Görselleştirme ve Quiz oluşturma için kullanılabilir.",
        "background.nested_forbidden": "Bir arka plan konuşması başka bir arka plan görevi başlatamaz.",
        "background.already_running": "Bu arka plan görevi zaten çalışıyor.",
        "background.not_found": "Arka plan görevi bulunamadı",
        "background.title": "{name} arka plan görevi",
        "background.status.completed": "{name} tamamlandı",
        "background.status.cancelled": "{name} iptal edildi",
        "background.status.failed": "{name} başarısız oldu",
        "capability.deep_research": "Derin araştırma",
        "capability.visualize": "Görselleştir",
        "capability.deep_question": "Quiz oluşturma",
        "capability.deep_solve": "Çözümle",
        "capability.ask_questions": "Soru sor",
        "capability.video_lesson": "Video dersi",
        "capability.math_animator": "Matematik animasyonu",
        "capability.audio_overview": "Sesli özet",
    },
    "pt": {
        "api.content_required": "o conteúdo é obrigatório",
        "api.invalid_channels_config": "Configuração de canais inválida",
        "api.partner_already_exists": "O parceiro '{name}' já existe",
        "api.partner_not_found": "Parceiro não encontrado",
        "api.partner_not_found_or_not_running": "Parceiro não encontrado ou não está em execução",
        "api.partner_not_running": "Parceiro não está em execução",
        "api.partner_stopped_start_required": "O parceiro está parado. Inicie-o antes de conversar.",
        "api.persona_already_exists": "A persona já existe: {name}",
        "api.persona_name_required": "O nome da persona é obrigatório",
        "api.persona_not_found": "Persona não encontrada: {name}",
        "api.soul_already_exists": "A personalidade '{name}' já existe",
        "api.soul_content_empty": "O conteúdo da personalidade personalizada está vazio",
        "api.soul_library_not_found": "A personalidade '{name}' não foi encontrada na biblioteca",
        "api.soul_not_found": "Personalidade não encontrada",
        "api.tool_not_found": "Ferramenta '{name}' não encontrada",
        "cli_apps.abi_mismatch": "O app de CLI {app!r} foi instalado para {installed}, mas este ambiente é {current}. Um administrador precisa reinstalá-lo.",
        "cli_apps.args_required": "{tool} precisa de uma lista 'args' — um argumento de linha de comando por elemento.",
        "cli_apps.entry_admin_only": "Os aplicativos de linha de comando são instalados por um administrador; peça ao seu administrador para adicionar este.",
        "cli_apps.install_in_progress": "Esse app já está sendo instalado.",
        "cli_apps.not_in_catalog": "Nenhum app de CLI chamado {id!r} no catálogo.",
        "cli_apps.not_installed": "O app de CLI {app!r} não está mais instalado nesta implantação.",
        "cli_apps.still_running": "{app} ainda está em execução ({seconds}s)",
        "mcp.configure_command_or_url": "Servidor {name!r}: configure um comando (stdio) ou uma URL.",
        "mcp.configure_before_testing": "Configure um comando (stdio) ou uma URL antes de testar.",
        "mcp.server_error": "Servidor {name!r}: {error}",
        "mcp.server_missing": "Nenhum servidor chamado {name!r} na sua lista.",
        "mcp.not_oauth": "Este servidor não usa OAuth; forneça uma credencial.",
        "mcp.oauth_callback_incomplete": "A resposta de autorização está incompleta.",
        "mcp.oauth_callback_unknown": "Essa autorização expirou ou já foi concluída. Inicie-a novamente.",
        "mcp.oauth_done": "Autorizado. Você pode fechar esta aba.",
        "mcp.oauth_failed": "Falha na autorização.",
        "mcp.catalog_entry_missing": "Nenhum serviço MCP chamado {id!r} no catálogo.",
        "mcp.entry_admin_only": "Este serviço é executado como um comando local e só pode ser adicionado por um administrador.",
        "mcp.tool_not_available": "Esta ferramenta não está disponível nesta conversa. Apenas as ferramentas listadas no prompt podem ser chamadas.",
        "sandbox.command_blocked": "Erro: comando bloqueado pela proteção de segurança (padrão perigoso).",
        "sandbox.disabled_for_account": "A execução de código está desativada para a sua conta.",
        "sandbox.no_backend": "nenhum backend de ambiente isolado disponível",
        "background.limit_reached": "Esta conversa já tem {limit} tarefas em segundo plano em execução.",
        "background.limit_continue": "Esta conversa já tem {limit} tarefas em segundo plano em execução. Continuando nesta conversa.",
        "background.moved": "Movido para segundo plano. Você pode continuar conversando enquanto esta tarefa é executada.",
        "background.confirm_needed": "A pesquisa aprofundada precisa de confirmação antes de começar.",
        "background.only_modes": "O trabalho em segundo plano só está disponível para pesquisa aprofundada, visualização e geração de quiz.",
        "background.nested_forbidden": "Uma conversa em segundo plano não pode iniciar outra tarefa em segundo plano.",
        "background.already_running": "Esta tarefa em segundo plano já está em execução.",
        "background.not_found": "Tarefa em segundo plano não encontrada",
        "background.title": "Tarefa em segundo plano: {name}",
        "background.status.completed": "{name} concluída",
        "background.status.cancelled": "{name} cancelada",
        "background.status.failed": "{name} falhou",
        "capability.deep_research": "Pesquisa aprofundada",
        "capability.visualize": "Visualizar",
        "capability.deep_question": "Geração de quiz",
        "capability.deep_solve": "Resolver",
        "capability.ask_questions": "Fazer perguntas",
        "capability.video_lesson": "Videoaula",
        "capability.math_animator": "Animação matemática",
        "capability.audio_overview": "Visão geral em áudio",
    },
    "en": {
        "api.content_required": "content is required",
        "api.invalid_channels_config": "Invalid channels config",
        "api.partner_already_exists": "Partner '{name}' already exists",
        "api.partner_not_found": "Partner not found",
        "api.partner_not_found_or_not_running": "Partner not found or not running",
        "api.partner_not_running": "Partner not running",
        "api.partner_stopped_start_required": "Partner is stopped. Start it before chatting.",
        "api.persona_already_exists": "Persona already exists: {name}",
        "api.persona_name_required": "Persona name is required",
        "api.persona_not_found": "Persona not found: {name}",
        "api.soul_already_exists": "Soul '{name}' already exists",
        "api.soul_content_empty": "Custom soul content is empty",
        "api.soul_library_not_found": "Soul '{name}' not found in library",
        "api.soul_not_found": "Soul not found",
        "api.tool_not_found": "Tool '{name}' not found",
        "cli_apps.abi_mismatch": (
            "The CLI app {app!r} was installed for {installed} but this runtime is "
            "{current}. An administrator needs to reinstall it."
        ),
        "cli_apps.args_required": (
            "{tool} needs an 'args' array — one command-line argument per element."
        ),
        "cli_apps.entry_admin_only": (
            "CLI apps are installed by an administrator; ask yours to add this one."
        ),
        "cli_apps.install_in_progress": "That app is already being installed.",
        "cli_apps.not_in_catalog": "No CLI app named {id!r} in the catalog.",
        "cli_apps.not_installed": (
            "The CLI app {app!r} is not installed on this deployment any more."
        ),
        "cli_apps.still_running": "{app} is still running ({seconds}s)",
        "mcp.configure_command_or_url": "Server {name!r}: configure either a command (stdio) or a url.",
        "mcp.configure_before_testing": "Configure either a command (stdio) or a url before testing.",
        "mcp.server_error": "Server {name!r}: {error}",
        "mcp.server_missing": "No server named {name!r} in your list.",
        "mcp.not_oauth": "This server does not use OAuth; give it a credential instead.",
        "mcp.oauth_callback_incomplete": "The authorization response was incomplete.",
        "mcp.oauth_callback_unknown": "That authorization has expired or already completed. Start it again.",
        "mcp.oauth_done": "Authorized. You can close this tab.",
        "mcp.oauth_failed": "Authorization failed.",
        "mcp.catalog_entry_missing": "No MCP service named {id!r} in the catalog.",
        "mcp.entry_admin_only": (
            "This service runs as a local command and can only be added by an administrator."
        ),
        "mcp.tool_not_available": (
            "This tool is not available in this conversation. "
            "Only the tools listed in the prompt can be called."
        ),
        "sandbox.command_blocked": "Error: command blocked by safety guard (dangerous pattern).",
        "sandbox.disabled_for_account": "Code execution is disabled for your account.",
        "sandbox.no_backend": "no sandbox backend available",
        "background.limit_reached": "This conversation already has {limit} background tasks running.",
        "background.limit_continue": "This conversation already has {limit} background tasks running. Continuing in this conversation instead.",
        "background.moved": "Moved to background. You can keep chatting while this task runs.",
        "background.confirm_needed": "Deep Research needs confirmation before it starts.",
        "background.only_modes": "Background work is only available for Research, Visualize, Quiz, Video Lesson, Math Animator, and Audio Overview.",
        "background.nested_forbidden": "A background conversation cannot start another background task.",
        "background.already_running": "This background task is already running.",
        "background.not_found": "Background task not found",
        "background.title": "{name} background task",
        "background.status.completed": "{name} completed",
        "background.status.cancelled": "{name} cancelled",
        "background.status.failed": "{name} failed",
        "capability.deep_research": "Research",
        "capability.visualize": "Visualize",
        "capability.deep_question": "Quiz",
        "capability.deep_solve": "Solve",
        "capability.ask_questions": "Ask Questions",
        "capability.video_lesson": "Video Lesson",
        "capability.math_animator": "Math Animator",
        "capability.audio_overview": "Audio Overview",
    },
    "zh": {
        "api.content_required": "content 不能为空",
        "api.invalid_channels_config": "渠道配置无效",
        "api.partner_already_exists": "伙伴 '{name}' 已存在",
        "api.partner_not_found": "未找到伙伴",
        "api.partner_not_found_or_not_running": "未找到伙伴或伙伴未运行",
        "api.partner_not_running": "伙伴未运行",
        "api.partner_stopped_start_required": "伙伴已停止。请先启动后再聊天。",
        "api.persona_already_exists": "Persona 已存在：{name}",
        "api.persona_name_required": "Persona 名称不能为空",
        "api.persona_not_found": "未找到 Persona：{name}",
        "api.soul_already_exists": "Soul '{name}' 已存在",
        "api.soul_content_empty": "自定义 soul 内容为空",
        "api.soul_library_not_found": "素材库中未找到 soul '{name}'",
        "api.soul_not_found": "未找到 soul",
        "api.tool_not_found": "未找到工具 '{name}'",
        "cli_apps.abi_mismatch": (
            "CLI 应用 {app!r} 是为 {installed} 安装的，当前运行环境是 {current}，需要管理员重新安装。"
        ),
        "cli_apps.args_required": "{tool} 需要 args 数组：每个命令行参数占一个元素。",
        "cli_apps.entry_admin_only": "CLI 应用由管理员安装，请联系管理员添加。",
        "cli_apps.install_in_progress": "该应用正在安装中。",
        "cli_apps.not_in_catalog": "目录中没有名为 {id!r} 的 CLI 应用。",
        "cli_apps.not_installed": "CLI 应用 {app!r} 已不在本部署中。",
        "cli_apps.still_running": "{app} 仍在运行（已 {seconds} 秒）",
        "mcp.configure_command_or_url": "服务器 {name!r}：请配置 command（stdio）或 url。",
        "mcp.configure_before_testing": "测试前请先配置 command（stdio）或 url。",
        "mcp.server_error": "服务器 {name!r}：{error}",
        "mcp.server_missing": "你的列表中没有名为 {name!r} 的服务器。",
        "mcp.not_oauth": "该服务器不使用 OAuth，请改为填写凭据。",
        "mcp.oauth_callback_incomplete": "授权回调信息不完整。",
        "mcp.oauth_callback_unknown": "该授权已过期或已完成，请重新发起。",
        "mcp.oauth_done": "已授权，可以关闭此页。",
        "mcp.oauth_failed": "授权失败。",
        "mcp.catalog_entry_missing": "目录中没有名为 {id!r} 的 MCP 服务。",
        "mcp.entry_admin_only": "该服务以本地命令方式运行，只能由管理员添加。",
        "mcp.tool_not_available": "该工具在本次对话中不可用，只能调用提示中列出的工具。",
        "sandbox.command_blocked": "错误：命令被安全防护拦截（匹配危险模式）。",
        "sandbox.disabled_for_account": "你的账号已禁用代码执行。",
        "sandbox.no_backend": "没有可用的沙箱后端",
        "background.limit_reached": "当前对话已有 {limit} 个后台任务在运行。",
        "background.limit_continue": "当前对话已有 {limit} 个后台任务在运行，无法再启动新的后台任务。已改为在当前对话中继续。",
        "background.moved": "已转入后台运行，你可以继续在当前对话中提问。",
        "background.confirm_needed": "深度研究开始前需要确认。",
        "background.only_modes": "后台任务仅支持研究、可视化、测验、视频讲解、数学动画和音频概览。",
        "background.nested_forbidden": "后台对话不能再启动另一个后台任务。",
        "background.already_running": "该后台任务已在运行。",
        "background.not_found": "未找到后台任务",
        "background.title": "{name}后台任务",
        "background.status.completed": "{name}已完成",
        "background.status.cancelled": "{name}已取消",
        "background.status.failed": "{name}执行失败",
        "capability.deep_research": "研究",
        "capability.visualize": "可视化",
        "capability.deep_question": "测验",
        "capability.deep_solve": "解题",
        "capability.ask_questions": "主动提问",
        "capability.video_lesson": "视频讲解",
        "capability.math_animator": "数学动画",
        "capability.audio_overview": "音频概览",
    },
    "zh-tw": {
        "api.content_required": "content 不能為空",
        "api.invalid_channels_config": "頻道設定無效",
        "api.partner_already_exists": "夥伴 '{name}' 已存在",
        "api.partner_not_found": "找不到夥伴",
        "api.partner_not_found_or_not_running": "找不到夥伴或夥伴未執行",
        "api.partner_not_running": "夥伴未執行",
        "api.partner_stopped_start_required": "夥伴已停止。請先啟動後再開始對話。",
        "api.persona_already_exists": "Persona 已存在：{name}",
        "api.persona_name_required": "Persona 名稱不能為空",
        "api.persona_not_found": "找不到 Persona：{name}",
        "api.soul_already_exists": "Soul '{name}' 已存在",
        "api.soul_content_empty": "自訂 soul 內容為空",
        "api.soul_library_not_found": "資源庫中找不到 soul '{name}'",
        "api.soul_not_found": "找不到 soul",
        "api.tool_not_found": "找不到工具 '{name}'",
        "cli_apps.abi_mismatch": (
            "CLI 應用程式 {app!r} 是為 {installed} 安裝的，目前執行環境為 {current}，需要管理員重新安裝。"
        ),
        "cli_apps.args_required": "{tool} 需要 args 陣列：每個命令列參數佔一個元素。",
        "cli_apps.entry_admin_only": "CLI 應用程式由管理員安裝，請聯絡管理員新增。",
        "cli_apps.install_in_progress": "該應用程式正在安裝中。",
        "cli_apps.not_in_catalog": "目錄中沒有名為 {id!r} 的 CLI 應用程式。",
        "cli_apps.not_installed": "CLI 應用程式 {app!r} 已不在本部署中。",
        "cli_apps.still_running": "{app} 仍在執行中（已 {seconds} 秒）",
        "mcp.configure_command_or_url": "伺服器 {name!r}：請設定 command（stdio）或 url。",
        "mcp.configure_before_testing": "測試前請先設定 command（stdio）或 url。",
        "mcp.server_error": "伺服器 {name!r}：{error}",
        "mcp.server_missing": "你的清單中沒有名為 {name!r} 的伺服器。",
        "mcp.not_oauth": "該伺服器不使用 OAuth，請改為填寫憑證。",
        "mcp.oauth_callback_incomplete": "授權回呼資訊不完整。",
        "mcp.oauth_callback_unknown": "該授權已過期或已完成，請重新發起。",
        "mcp.oauth_done": "已完成授權，可以關閉此分頁。",
        "mcp.oauth_failed": "授權失敗。",
        "mcp.catalog_entry_missing": "目錄中沒有名為 {id!r} 的 MCP 服務。",
        "mcp.entry_admin_only": "該服務以本機命令方式執行，只能由管理員新增。",
        "mcp.tool_not_available": "該工具在本次對話中無法使用，只能呼叫提示中列出的工具。",
        "sandbox.command_blocked": "錯誤：命令被安全防護攔截（符合危險模式）。",
        "sandbox.disabled_for_account": "你的帳號已停用程式碼執行。",
        "sandbox.no_backend": "沒有可用的沙箱後端",
        "background.limit_reached": "目前對話已有 {limit} 個背景任務在執行。",
        "background.limit_continue": "目前對話已有 {limit} 個背景任務在執行，無法再啟動新的背景任務。已改為在目前對話中繼續。",
        "background.moved": "已轉入背景執行，你可以繼續在目前對話中提問。",
        "background.confirm_needed": "深度研究開始前需要確認。",
        "background.only_modes": "背景任務僅支援深度研究、視覺化和題目產生。",
        "background.nested_forbidden": "背景對話不能再啟動另一個背景任務。",
        "background.already_running": "該背景任務已在執行。",
        "background.not_found": "找不到背景任務",
        "background.title": "{name}背景任務",
        "background.status.completed": "{name}已完成",
        "background.status.cancelled": "{name}已取消",
        "background.status.failed": "{name}執行失敗",
        "capability.deep_research": "深度研究",
        "capability.visualize": "視覺化",
        "capability.deep_question": "題目產生",
        "capability.deep_solve": "解題",
        "capability.ask_questions": "主動提問",
        "capability.video_lesson": "影片講解",
        "capability.math_animator": "數學動畫",
        "capability.audio_overview": "音訊概覽",
    },
    "fr": {
        "api.content_required": "le contenu est requis",
        "api.invalid_channels_config": "Configuration des canaux invalide",
        "api.partner_already_exists": "Le partenaire « {name} » existe déjà",
        "api.partner_not_found": "Partenaire introuvable",
        "api.partner_not_found_or_not_running": "Partenaire introuvable ou non démarré",
        "api.partner_not_running": "Le partenaire n’est pas démarré",
        "api.partner_stopped_start_required": (
            "Le partenaire est arrêté. Démarrez-le avant de discuter."
        ),
        "api.persona_already_exists": "Le persona existe déjà : {name}",
        "api.persona_name_required": "Le nom du persona est requis",
        "api.persona_not_found": "Persona introuvable : {name}",
        "api.soul_already_exists": "Le soul « {name} » existe déjà",
        "api.soul_content_empty": "Le contenu personnalisé du soul est vide",
        "api.soul_library_not_found": "Soul « {name} » introuvable dans la bibliothèque",
        "api.soul_not_found": "Soul introuvable",
        "api.tool_not_found": "Outil « {name} » introuvable",
        "cli_apps.abi_mismatch": (
            "L’application CLI {app!r} a été installée pour {installed}, mais ce runtime "
            "est {current}. Un administrateur doit la réinstaller."
        ),
        "cli_apps.args_required": (
            "{tool} nécessite un tableau « args » — un argument de ligne de commande par élément."
        ),
        "cli_apps.entry_admin_only": (
            "Les applications CLI sont installées par un administrateur ; "
            "demandez-lui d’ajouter celle-ci."
        ),
        "cli_apps.install_in_progress": "Cette application est déjà en cours d’installation.",
        "cli_apps.not_in_catalog": "Aucune application CLI nommée {id!r} dans le catalogue.",
        "cli_apps.not_installed": (
            "L’application CLI {app!r} n’est plus installée sur ce déploiement."
        ),
        "cli_apps.still_running": "{app} est toujours en cours d’exécution ({seconds} s)",
        "mcp.configure_command_or_url": (
            "Serveur {name!r} : configurez soit une command (stdio), soit une url."
        ),
        "mcp.configure_before_testing": (
            "Configurez une command (stdio) ou une url avant de tester."
        ),
        "mcp.server_error": "Serveur {name!r} : {error}",
        "mcp.server_missing": "Aucun serveur nommé {name!r} dans votre liste.",
        "mcp.not_oauth": ("Ce serveur n’utilise pas OAuth ; fournissez-lui plutôt un identifiant."),
        "mcp.oauth_callback_incomplete": "La réponse d’autorisation est incomplète.",
        "mcp.oauth_callback_unknown": (
            "Cette autorisation a expiré ou est déjà terminée. Recommencez."
        ),
        "mcp.oauth_done": "Autorisé. Vous pouvez fermer cet onglet.",
        "mcp.oauth_failed": "L’autorisation a échoué.",
        "mcp.catalog_entry_missing": "Aucun service MCP nommé {id!r} dans le catalogue.",
        "mcp.entry_admin_only": (
            "Ce service s’exécute comme commande locale et ne peut être ajouté que "
            "par un administrateur."
        ),
        "mcp.tool_not_available": (
            "Cet outil n’est pas disponible dans cette conversation. Seuls les outils "
            "listés dans l’invite peuvent être appelés."
        ),
        "sandbox.command_blocked": (
            "Erreur : commande bloquée par le garde-fou de sécurité (motif dangereux)."
        ),
        "sandbox.disabled_for_account": "L’exécution de code est désactivée pour votre compte.",
        "sandbox.no_backend": "aucun backend de bac à sable disponible",
        "background.limit_reached": "Cette conversation a déjà {limit} tâches en arrière-plan en cours.",
        "background.limit_continue": "Cette conversation a déjà {limit} tâches en arrière-plan en cours. Poursuite dans cette conversation.",
        "background.moved": "Passé en arrière-plan. Vous pouvez continuer à discuter pendant que cette tâche s’exécute.",
        "background.confirm_needed": "La recherche approfondie doit être confirmée avant de commencer.",
        "background.only_modes": "Le travail en arrière-plan n’est disponible que pour la recherche approfondie, la visualisation et la génération de quiz.",
        "background.nested_forbidden": "Une conversation en arrière-plan ne peut pas démarrer une autre tâche en arrière-plan.",
        "background.already_running": "Cette tâche en arrière-plan est déjà en cours.",
        "background.not_found": "Tâche en arrière-plan introuvable",
        "background.title": "Tâche en arrière-plan : {name}",
        "background.status.completed": "{name} terminé",
        "background.status.cancelled": "{name} annulé",
        "background.status.failed": "{name} en échec",
        "capability.deep_research": "Recherche approfondie",
        "capability.visualize": "Visualiser",
        "capability.deep_question": "Génération de quiz",
        "capability.deep_solve": "Résoudre",
        "capability.ask_questions": "Poser des questions",
        "capability.video_lesson": "Leçon vidéo",
        "capability.math_animator": "Animation mathématique",
        "capability.audio_overview": "Aperçu audio",
    },
    "hu": {
        "api.content_required": "a tartalom kötelező",
        "api.invalid_channels_config": "Érvénytelen csatornabeállítás",
        "api.partner_already_exists": "'{name}' nevű partner már létezik",
        "api.partner_not_found": "A partner nem található",
        "api.partner_not_found_or_not_running": "A partner nem található vagy nem fut",
        "api.partner_not_running": "A partner nem fut",
        "api.partner_stopped_start_required": "A partner le van állítva. Beszélgetés előtt indítsa el.",
        "api.persona_already_exists": "A persona már létezik: {name}",
        "api.persona_name_required": "A persona neve kötelező",
        "api.persona_not_found": "A persona nem található: {name}",
        "api.soul_already_exists": "A(z) '{name}' soul már létezik",
        "api.soul_content_empty": "Az egyéni soul tartalma üres",
        "api.soul_library_not_found": "A(z) '{name}' soul nem található a könyvtárban",
        "api.soul_not_found": "A soul nem található",
        "api.tool_not_found": "A(z) '{name}' eszköz nem található",
        "cli_apps.abi_mismatch": (
            "A(z) {app!r} CLI-alkalmazás {installed} rendszerre települt, de ez a futókörnyezet "
            "{current}. A rendszergazdának újra kell telepítenie."
        ),
        "cli_apps.args_required": (
            "{tool} egy 'args' tömböt vár — elemenként egy parancssori argumentumot."
        ),
        "cli_apps.entry_admin_only": (
            "A CLI-alkalmazásokat a rendszergazda telepíti; kérje meg, hogy adja hozzá ezt is."
        ),
        "cli_apps.install_in_progress": "Ez az alkalmazás már telepítés alatt áll.",
        "cli_apps.not_in_catalog": "Nincs {id!r} nevű CLI-alkalmazás a katalógusban.",
        "cli_apps.not_installed": (
            "A(z) {app!r} CLI-alkalmazás már nincs telepítve ezen a telepítésen."
        ),
        "cli_apps.still_running": "{app} még fut ({seconds} s)",
        "mcp.configure_command_or_url": "{name!r} kiszolgáló: állítson be vagy egy parancsot (stdio), vagy egy url-t.",
        "mcp.configure_before_testing": "Tesztelés előtt állítson be vagy egy parancsot (stdio), vagy egy url-t.",
        "mcp.server_error": "{name!r} kiszolgáló: {error}",
        "mcp.server_missing": "Nincs {name!r} nevű kiszolgáló a listáján.",
        "mcp.not_oauth": "Ez a kiszolgáló nem használ OAuth-ot; adjon meg inkább egy hitelesítő adatot.",
        "mcp.oauth_callback_incomplete": "Az engedélyezési válasz hiányos volt.",
        "mcp.oauth_callback_unknown": "Ez az engedélyezés lejárt vagy már befejeződött. Indítsa újra.",
        "mcp.oauth_done": "Engedélyezve. Bezárhatja ezt a lapot.",
        "mcp.oauth_failed": "Az engedélyezés nem sikerült.",
        "mcp.catalog_entry_missing": "Nincs {id!r} nevű MCP-szolgáltatás a katalógusban.",
        "mcp.entry_admin_only": (
            "Ez a szolgáltatás helyi parancsként fut, ezért csak rendszergazda adhatja hozzá."
        ),
        "mcp.tool_not_available": (
            "Ez az eszköz ebben a beszélgetésben nem érhető el. "
            "Csak a promptban felsorolt eszközök hívhatók."
        ),
        "sandbox.command_blocked": "Hiba: a parancsot a biztonsági őr blokkolta (veszélyes minta).",
        "sandbox.disabled_for_account": "A kódvégrehajtás ki van kapcsolva az Ön fiókjában.",
        "sandbox.no_backend": "nincs elérhető sandbox-háttér",
        "background.limit_reached": "Ebben a beszélgetésben már {limit} háttérfeladat fut.",
        "background.limit_continue": "Ebben a beszélgetésben már {limit} háttérfeladat fut. A folytatás ebben a beszélgetésben történik.",
        "background.moved": "Háttérbe helyezve. A feladat futása közben tovább beszélgethet.",
        "background.confirm_needed": "A mélyreható kutatás indítása előtt megerősítés szükséges.",
        "background.only_modes": "Háttérmunka csak mélyreható kutatáshoz, vizualizációhoz és kvízkészítéshez érhető el.",
        "background.nested_forbidden": "Egy háttérbeszélgetés nem indíthat újabb háttérfeladatot.",
        "background.already_running": "Ez a háttérfeladat már fut.",
        "background.not_found": "A háttérfeladat nem található",
        "background.title": "{name} háttérfeladat",
        "background.status.completed": "{name} befejezve",
        "background.status.cancelled": "{name} megszakítva",
        "background.status.failed": "{name} sikertelen",
        "capability.deep_research": "Mélyreható kutatás",
        "capability.visualize": "Vizualizáció",
        "capability.deep_question": "Kvízkészítés",
        "capability.deep_solve": "Megoldás",
        "capability.ask_questions": "Kérdésfeltevés",
        "capability.video_lesson": "Videólecke",
        "capability.math_animator": "Matematikai animáció",
        "capability.audio_overview": "Hangos áttekintés",
    },
    "ru": {
        "api.content_required": "Содержимое обязательно",
        "api.invalid_channels_config": "Недопустимая конфигурация каналов",
        "api.partner_already_exists": "Партнёр «{name}» уже существует",
        "api.partner_not_found": "Партнёр не найден",
        "api.partner_not_found_or_not_running": "Партнёр не найден или не запущен",
        "api.partner_not_running": "Партнёр не запущен",
        "api.partner_stopped_start_required": "Партнёр остановлен. Запустите его, чтобы начать чат.",
        "api.persona_already_exists": "Персона уже существует: {name}",
        "api.persona_name_required": "Укажите имя персоны",
        "api.persona_not_found": "Персона не найдена: {name}",
        "api.soul_already_exists": "Характер «{name}» уже существует",
        "api.soul_content_empty": "Текст пользовательского характера пуст",
        "api.soul_library_not_found": "Характер «{name}» не найден в библиотеке",
        "api.soul_not_found": "Характер не найден",
        "api.tool_not_found": "Инструмент «{name}» не найден",
        "cli_apps.abi_mismatch": (
            "CLI-приложение {app!r} установлено для {installed}, а эта среда выполнения — "
            "{current}. Администратору нужно переустановить его."
        ),
        "cli_apps.args_required": (
            "{tool} ожидает массив 'args' — по одному аргументу командной строки на элемент."
        ),
        "cli_apps.entry_admin_only": (
            "CLI-приложения устанавливает администратор; попросите его добавить это приложение."
        ),
        "cli_apps.install_in_progress": "Это приложение уже устанавливается.",
        "cli_apps.not_in_catalog": "В каталоге нет CLI-приложения {id!r}.",
        "cli_apps.not_installed": "CLI-приложение {app!r} больше не установлено в этом развёртывании.",
        "cli_apps.still_running": "{app} всё ещё выполняется ({seconds} с)",
        "mcp.configure_command_or_url": "Сервер {name!r}: укажите команду (stdio) или URL.",
        "mcp.configure_before_testing": "Перед проверкой укажите команду (stdio) или URL.",
        "mcp.server_error": "Сервер {name!r}: {error}",
        "mcp.server_missing": "В вашем списке нет сервера {name!r}.",
        "mcp.not_oauth": "Этот сервер не использует OAuth; укажите для него учётные данные.",
        "mcp.oauth_callback_incomplete": "Ответ авторизации неполный.",
        "mcp.oauth_callback_unknown": "Срок этой авторизации истёк, или она уже завершена. Начните заново.",
        "mcp.oauth_done": "Авторизация выполнена. Эту вкладку можно закрыть.",
        "mcp.oauth_failed": "Не удалось выполнить авторизацию.",
        "mcp.catalog_entry_missing": "В каталоге нет MCP-сервиса {id!r}.",
        "mcp.entry_admin_only": (
            "Этот сервис запускается как локальная команда, и добавить его может только администратор."
        ),
        "mcp.tool_not_available": (
            "Этот инструмент недоступен в этом разговоре. Вызывать можно только инструменты, "
            "перечисленные в промпте."
        ),
        "sandbox.command_blocked": "Ошибка: команда заблокирована защитой (опасный шаблон).",
        "sandbox.disabled_for_account": "Выполнение кода отключено для вашей учётной записи.",
        "sandbox.no_backend": "нет доступного бэкенда песочницы",
        "background.limit_reached": "В этой беседе уже выполняется {limit} фоновых задач.",
        "background.limit_continue": "В этой беседе уже выполняется {limit} фоновых задач. Продолжаем в этой беседе.",
        "background.moved": "Перенесено в фон. Можно продолжать общение, пока задача выполняется.",
        "background.confirm_needed": "Перед запуском глубокого исследования нужно подтверждение.",
        "background.only_modes": "Фоновая работа доступна только для глубокого исследования, визуализации и генерации вопросов.",
        "background.nested_forbidden": "Фоновая беседа не может запустить ещё одну фоновую задачу.",
        "background.already_running": "Это фоновое задание уже выполняется.",
        "background.not_found": "Фоновое задание не найдено",
        "background.title": "Фоновое задание: {name}",
        "background.status.completed": "{name} завершено",
        "background.status.cancelled": "{name} отменено",
        "background.status.failed": "{name} завершилось ошибкой",
        "capability.deep_research": "Глубокое исследование",
        "capability.visualize": "Визуализация",
        "capability.deep_question": "Генерация вопросов",
        "capability.deep_solve": "Решение",
        "capability.ask_questions": "Активные вопросы",
        "capability.video_lesson": "Видеоурок",
        "capability.math_animator": "Математическая анимация",
        "capability.audio_overview": "Аудиообзор",
    },
    "es": {
        "api.content_required": "el contenido es obligatorio",
        "api.invalid_channels_config": "La configuración de canales no es válida",
        "api.partner_already_exists": "El compañero '{name}' ya existe",
        "api.partner_not_found": "No se ha encontrado el compañero",
        "api.partner_not_found_or_not_running": (
            "No se ha encontrado el compañero o no está en ejecución"
        ),
        "api.partner_not_running": "El compañero no está en ejecución",
        "api.partner_stopped_start_required": (
            "El compañero está detenido. Inícialo antes de chatear."
        ),
        "api.persona_already_exists": "La persona ya existe: {name}",
        "api.persona_name_required": "El nombre de la persona es obligatorio",
        "api.persona_not_found": "No se ha encontrado la persona: {name}",
        "api.soul_already_exists": "El perfil '{name}' ya existe",
        "api.soul_content_empty": "El contenido del perfil personalizado está vacío",
        "api.soul_library_not_found": "No se ha encontrado el perfil '{name}' en la biblioteca",
        "api.soul_not_found": "No se ha encontrado el perfil",
        "api.tool_not_found": "No se ha encontrado la herramienta '{name}'",
        "cli_apps.abi_mismatch": (
            "La aplicación CLI {app!r} se instaló para {installed}, pero este entorno "
            "usa {current}. Un administrador debe reinstalarla."
        ),
        "cli_apps.args_required": (
            "{tool} necesita un array 'args', con un argumento de la línea de comandos "
            "por elemento."
        ),
        "cli_apps.entry_admin_only": (
            "Las aplicaciones CLI las instala un administrador; pídele que añada esta."
        ),
        "cli_apps.install_in_progress": "Esa aplicación ya se está instalando.",
        "cli_apps.not_in_catalog": "No hay ninguna aplicación CLI llamada {id!r} en el catálogo.",
        "cli_apps.not_installed": (
            "La aplicación CLI {app!r} ya no está instalada en este despliegue."
        ),
        "cli_apps.still_running": "{app} sigue en ejecución ({seconds} s)",
        "mcp.configure_command_or_url": (
            "Servidor {name!r}: configura un comando (stdio) o una URL."
        ),
        "mcp.configure_before_testing": "Configura un comando (stdio) o una URL antes de probar.",
        "mcp.server_error": "Servidor {name!r}: {error}",
        "mcp.server_missing": "No hay ningún servidor llamado {name!r} en tu lista.",
        "mcp.not_oauth": "Este servidor no usa OAuth; proporciona una credencial.",
        "mcp.oauth_callback_incomplete": "La respuesta de autorización estaba incompleta.",
        "mcp.oauth_callback_unknown": (
            "Esa autorización ha caducado o ya se ha completado. Iníciala de nuevo."
        ),
        "mcp.oauth_done": "Autorización completada. Ya puedes cerrar esta pestaña.",
        "mcp.oauth_failed": "La autorización ha fallado.",
        "mcp.catalog_entry_missing": "No hay ningún servicio MCP llamado {id!r} en el catálogo.",
        "mcp.entry_admin_only": (
            "Este servicio se ejecuta como un comando local y solo puede añadirlo un administrador."
        ),
        "mcp.tool_not_available": (
            "Esta herramienta no está disponible en esta conversación. "
            "Solo se pueden usar las herramientas incluidas en el prompt."
        ),
        "sandbox.command_blocked": (
            "Error: el comando ha sido bloqueado por la protección de seguridad."
        ),
        "sandbox.disabled_for_account": "La ejecución de código está desactivada para tu cuenta.",
        "sandbox.no_backend": "no hay ningún entorno aislado disponible",
        "background.limit_reached": (
            "Esta conversación ya tiene {limit} tareas en segundo plano en ejecución."
        ),
        "background.limit_continue": (
            "Esta conversación ya tiene {limit} tareas en segundo plano en ejecución. "
            "Se continuará en esta conversación."
        ),
        "background.moved": (
            "Movido a segundo plano. Puedes seguir chateando mientras esta tarea se ejecuta."
        ),
        "background.confirm_needed": (
            "Investigación profunda requiere confirmación antes de comenzar."
        ),
        "background.only_modes": (
            "La ejecución en segundo plano solo está disponible para Investigación, Visualizar, "
            "Cuestionario, Lección en video, Animador matemático y Resumen en audio."
        ),
        "background.nested_forbidden": (
            "Una conversación en segundo plano no puede iniciar otra tarea en segundo plano."
        ),
        "background.already_running": "Esta tarea en segundo plano ya está en ejecución.",
        "background.not_found": "No se encontró la tarea en segundo plano",
        "background.title": "Tarea en segundo plano de {name}",
        "background.status.completed": "{name} completado",
        "background.status.cancelled": "{name} cancelado",
        "background.status.failed": "{name} falló",
        "capability.deep_research": "Investigación",
        "capability.visualize": "Visualizar",
        "capability.deep_question": "Cuestionario",
        "capability.deep_solve": "Resolver",
        "capability.ask_questions": "Hacer preguntas",
        "capability.video_lesson": "Lección en video",
        "capability.math_animator": "Animador matemático",
        "capability.audio_overview": "Resumen en audio",
    },
}


def current_language(default: str = "en") -> str:
    try:
        from deeptutor.services.settings.interface_settings import get_ui_language

        return _parse_language(get_ui_language(default=default))
    except Exception:
        return _parse_language(default)


def t(key: str, default: str = "", *, language: str | None = None, **kwargs: Any) -> str:
    lang = _parse_language(language) if language else current_language()
    text = _MESSAGES.get(lang, {}).get(key) or _MESSAGES["en"].get(key) or default
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text


__all__ = ["current_language", "t"]

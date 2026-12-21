"""Web UI translations of the config schema (``cui/schema``): field label / help and validation
messages, keyed by the English source. Same shape as a CUI language file (``cui/locales/<code>.json``);
anything missing falls back to English.

A Python module rather than a JSON file: the repo's .gitignore drops ``*.json`` outside a few
folders, and PyInstaller bundles a module without extra data-file settings.
"""

ZH_TW = {
    "fields": {
        "general.interaction_mode": {
            "label": "操作模式",
            "help": "kcauto 跟遊戲溝通的方式：chrome_driver（Chrome "
            "DevTools）、direct_control（直接操作桌面滑鼠）或 poi（POI API "
            "Forwarder 外掛）。",
        },
        "general.jst_offset": {
            "label": "與日本時間的時差（小時）",
            "help": "與日本標準時間（JST）的時差，排程和依時間觸發的動作會用到。",
        },
        "general.chrome_dev_port": {
            "label": "Chrome DevTools 連接埠",
            "help": "Chrome DevTools Protocol 使用的連接埠。不確定的話請保持原值。",
        },
        "general.poi_api_port": {
            "label": "POI API 連接埠",
            "help": "POI API forwarder 使用的連接埠。不確定的話請保持原值。",
        },
        "general.poi_control_port": {
            "label": "POI 控制連接埠",
            "help": "操作模式為 poi 時，截圖和點擊用的本機連接埠。",
        },
        "general.paused": {
            "label": "啟動時暫停",
            "help": "kcauto 啟動後是否先暫停。目前沒有作用（依 wiki，2025/07/17）；要暫停請在 CUI "
            "按空白鍵，或用這裡上方的「暫停」。",
        },
        "combat.enabled": {"label": "啟用出擊", "help": "是否啟用出擊模組。"},
        "combat.sortie_map": {
            "label": "出擊海域",
            "help": "海域編號，例如 1-1、3-5、6-4 或 E-1，也可以在後面加目標節點，例如 2-2-A 或 "
            "7-2-G（需要對應的 noro6 預設）。填 auto 會自動選海域。",
        },
        "combat.fleet_mode": {
            "label": "艦隊模式",
            "help": "standard：單一艦隊；strike：支援艦隊（使用第 3 "
            "艦隊）；tcf：輸送護衛部隊；ctf：空母機動部隊；stf：水上打擊部隊。",
        },
        "combat.fleet_presets": {
            "label": "編成預設",
            "help": "出擊時使用的遊戲內編成記錄（1-15），或填 auto 自動選擇。",
        },
        "combat.check_fatigue": {
            "label": "檢查疲勞",
            "help": "出擊前是否檢查艦娘的士氣（疲勞）。",
        },
        "combat.check_lbas_fatigue": {
            "label": "檢查基地航空隊疲勞",
            "help": "出擊前是否檢查基地航空隊的疲勞。",
        },
        "combat.clear_stop": {
            "label": "攻略完成後停止",
            "help": "海域攻略完成後是否停止出擊。",
        },
        "combat.paused_after_fleetswitch": {
            "label": "換船後暫停",
            "help": "換船後暫停，讓你自己調整艦隊和裝備。只有設為開啟時才會暫停。",
        },
        "combat.port_check": {
            "label": "檢查港口容量",
            "help": "出擊前是否檢查港口（艦船數）是否已滿。",
        },
        "combat.reserve_repair_dock": {
            "label": "保留入渠船塢",
            "help": "是否保留一個入渠船塢給緊急維修用。目前沒有程式讀取這個設定；保留空船塢請用「保持一格空船塢」。",
        },
        "combat.retreat_limit": {
            "label": "撤退的損傷程度",
            "help": "達到這個損傷程度就撤退。0 不撤退、1 擦傷、2 小破、3 中破、4 大破。",
        },
        "combat.repair_limit": {
            "label": "入渠的損傷程度",
            "help": "達到這個損傷程度就自動入渠。",
        },
        "combat.repair_bucket_threshold": {
            "label": "高速修復保留數",
            "help": "高速修復材剩不到這個數量時就不使用。",
        },
        "combat.repair_timelimit_hours": {
            "label": "自然入渠時間上限（小時）",
            "help": "入渠時間超過這個值才使用高速修復；會和分鐘相加。",
        },
        "combat.repair_timelimit_minutes": {
            "label": "自然入渠時間上限（分鐘）",
            "help": "入渠時間超過這麼多分鐘才使用高速修復。",
        },
        "combat.retreat_points": {
            "label": "撤退節點",
            "help": "艦隊要在這些節點撤退，例如 A、B、C。",
        },
        "combat.push_nodes": {
            "label": "強制進擊節點（危險）",
            "help": "不論損傷都會繼續進擊的節點。大破進擊可能會沉船，請小心使用。",
        },
        "combat.node_selects": {
            "label": "分歧路線",
            "help": "在分歧點選擇的路線，格式為 起點>目的地，例如 A>B。",
        },
        "combat.node_formations": {
            "label": "各節點陣形",
            "help": "每個節點使用的陣形，格式為 節點:陣形，例如 A:line_ahead。",
        },
        "combat.node_night_battles": {
            "label": "各節點夜戰",
            "help": "每個節點是否進入夜戰，格式為 節點:True 或 節點:False。",
        },
        "combat.node_smoke": {
            "label": "使用煙幕的節點",
            "help": "要使用煙幕發生裝置的節點名稱。",
        },
        "combat.lbas_groups": {
            "label": "出動的基地航空隊",
            "help": "要出動的基地航空隊編號（1、2、3）。",
        },
        "combat.lbas_group_1_nodes": {
            "label": "第 1 基地航空隊目標節點",
            "help": "第 1 基地航空隊的攻擊目標：剛好 0 或 2 個節點，例如 A、A。",
        },
        "combat.lbas_group_2_nodes": {
            "label": "第 2 基地航空隊目標節點",
            "help": "第 2 基地航空隊的攻擊目標：剛好 0 或 2 個節點。",
        },
        "combat.lbas_group_3_nodes": {
            "label": "第 3 基地航空隊目標節點",
            "help": "第 3 基地航空隊的攻擊目標：剛好 0 或 2 個節點。",
        },
        "combat.override": {
            "label": "允許覆寫出擊設定",
            "help": "設為關閉時，改用 data/combat 裡的預設出擊設定。",
        },
        "expedition.enabled": {"label": "啟用遠征", "help": "是否啟用遠征模組。"},
        "expedition.fleet_2": {
            "label": "第 2 艦隊遠征",
            "help": "第 2 艦隊要跑的遠征編號，或填 auto 自動選擇。",
        },
        "expedition.fleet_3": {
            "label": "第 3 艦隊遠征",
            "help": "第 3 艦隊要跑的遠征編號，或填 auto 自動選擇。",
        },
        "expedition.fleet_4": {
            "label": "第 4 艦隊遠征",
            "help": "第 4 艦隊要跑的遠征編號，或填 auto 自動選擇。",
        },
        "expedition.fleet_preset": {
            "label": "遠征編成預設",
            "help": "目前只支援 auto 或不使用（停用）。",
        },
        "expedition.great_success_switch": {
            "label": "大成功換船",
            "help": "派出艦隊前，如果換上閃光（士氣高）的艦娘（含大發動艇）能提高大成功率，就自動換船；會選能達到最高成功率中最省的編成。只適用一般類型的遠征，auto "
            "模式下不使用。",
        },
        "expedition.return_lead_seconds": {
            "label": "提前判斷回港（秒）",
            "help": "比 API 的回港時間提早幾秒就當作已回港，遊戲大約早 35 秒就能收。顯示的回港時間仍是 API 原值。填 0 等於舊行為。",
        },
        "expedition.desire_oil": {"label": "燃料目標", "help": "遠征要維持的燃料量。"},
        "expedition.desire_ammo": {"label": "彈藥目標", "help": "遠征要維持的彈藥量。"},
        "expedition.desire_steel": {
            "label": "鋼材目標",
            "help": "遠征要維持的鋼材量。",
        },
        "expedition.desire_bauxite": {
            "label": "鋁土目標",
            "help": "遠征要維持的鋁土量。",
        },
        "expedition.desire_bucket": {
            "label": "高速修復材目標",
            "help": "遠征要維持的高速修復材數量。",
        },
        "expedition.desire_devmat": {
            "label": "開發資材目標",
            "help": "遠征要維持的開發資材數量。",
        },
        "pvp.enabled": {
            "label": "啟用演習",
            "help": "是否自動進行演習。出擊艦隊是聯合艦隊時不能啟用。",
        },
        "pvp.fleet_preset": {
            "label": "演習編成預設",
            "help": "演習使用的編成記錄（1-15）、auto，或停用。",
        },
        "quest.enabled": {"label": "啟用任務", "help": "是否自動接受和完成任務。"},
        "quest.quests": {
            "label": "任務清單",
            "help": "要自動接受和完成的任務代號，例如 Bd1、Bw1、C2。",
        },
        "factory.enabled": {"label": "啟用工廠", "help": "是否啟用建造和開發。"},
        "factory.build_recipe": {
            "label": "建造配方",
            "help": "建造艦娘的資源配方 [燃料, 彈藥, 鋼材, 鋁土]。",
        },
        "factory.build_secretary": {
            "label": "建造秘書艦",
            "help": "建造時的秘書艦：艦種或艦船 ID。",
        },
        "factory.develop_recipe": {
            "label": "開發配方",
            "help": "開發裝備的資源配方 [燃料, 彈藥, 鋼材, 鋁土]。",
        },
        "factory.develop_secretary": {
            "label": "開發秘書艦",
            "help": "開發時的秘書艦：艦種或艦船 ID。",
        },
        "scheduler.enabled": {"label": "啟用排程器", "help": "是否啟用排程器。"},
        "scheduler.rules": {
            "label": "排程規則",
            "help": "每行一條，格式為 條件:值:動作:模組[:額外]。例如 time:0230:stop:kcauto（02:30 "
            "停止 kcauto）、sorties_run:15:stop:combat（出擊 15 次後停止出擊）。CUI "
            "只管理這兩種規則。",
        },
        "passive_repair.enabled": {
            "label": "啟用被動入渠",
            "help": "是否自動管理入渠船塢。",
        },
        "passive_repair.repair_threshold": {
            "label": "入渠的損傷程度",
            "help": "達到這個損傷程度就觸發被動入渠（1-4）。",
        },
        "passive_repair.slots_to_reserve": {
            "label": "保留的船塢數",
            "help": "保留給緊急維修的入渠船塢數量。",
        },
        "passive_repair.keep_one_dock_free": {
            "label": "保持一格空船塢",
            "help": "船塢全滿時，對剩餘時間最長的那格使用高速修復，讓至少空出一格。",
        },
        "passive_repair.keep_free_min_minutes": {
            "label": "空船塢用桶門檻（分鐘）",
            "help": "剩餘時間最長的那格超過這麼多分鐘，才為了空出船塢使用高速修復。",
        },
        "passive_repair.expedition_enabled": {
            "label": "修理遠征艦",
            "help": "遠征派遣前先修理受損的遠征艦；修理期間那支艦隊留在港內等待。",
        },
        "passive_repair.expedition_threshold": {
            "label": "遠征艦入渠的損傷程度",
            "help": "遠征艦達到這個損傷程度就修理（1-4）。",
        },
        "passive_repair.expedition_bucket_minutes": {
            "label": "遠征艦用桶門檻（分鐘）",
            "help": "遠征艦修理時間超過這麼多分鐘就使用高速修復；高速修復不夠用時，不修直接派遣。",
        },
        "passive_repair.sparkle_threshold": {
            "label": "刷閃艦入渠的損傷程度",
            "help": "刷閃艦達到這個損傷程度就修理（1-4）。",
        },
        "ship_rotation.enabled": {
            "label": "艦船輪替",
            "help": "是否啟用艦船輪替。規則來自選定的設定檔。",
        },
        "ship_rotation.profile": {
            "label": "輪替設定檔",
            "help": "使用 configs/ship_rotation_profiles.json "
            "裡的哪一組設定。清單從那個檔案讀取（沒有自己的副本時，讀 "
            "template/configs/ship_rotation_profiles.json）。",
        },
        "sparkle.enabled": {
            "label": "自動刷閃",
            "help": "讓驅逐艦擔任第 1 艦隊旗艦出擊 1-1，直到士氣達到目標。出擊模組沒有要出擊時就會執行，每輪最多出擊一次。",
        },
        "sparkle.target_morale": {
            "label": "目標士氣",
            "help": "刷到士氣達到這個值為止（50 以上就算閃光）。",
        },
        "sparkle.min_level": {
            "label": "最低等級",
            "help": "只刷這個等級以上的驅逐艦。",
        },
        "sparkle.escort_below_level": {
            "label": "低於此等級加陪刷艦",
            "help": "目標艦低於這個等級時，會配陪刷艦一起出擊，陪刷艦裝防禦裝備。",
        },
        "sparkle.escort_level": {
            "label": "陪刷艦等級",
            "help": "挑來當陪刷艦的驅逐艦等級。",
        },
        "sparkle.escort_count": {
            "label": "陪刷艦數量",
            "help": "低等級目標艦出擊時帶幾艘陪刷艦。閒置的艦不夠時會少帶。",
        },
        "sparkle.attack_equipment": {
            "label": "攻擊裝備",
            "help": "目標艦的裝備型號 ID，好的排前面。留空：自動挑能裝的火力＋雷裝最高的裝備。",
        },
        "sparkle.defense_equipment": {
            "label": "防禦裝備",
            "help": "陪刷艦的裝備型號 ID，好的排前面。留空：自動挑能裝的裝甲＋迴避最高的裝備。",
        },
        "event_reset.enabled": {
            "label": "啟用活動重置",
            "help": "是否啟用活動海域的難度重置。",
        },
        "event_reset.farm_difficulty": {
            "label": "刷圖難度",
            "help": "刷圖時使用的難度（1-4）。",
        },
        "event_reset.reset_difficulty": {
            "label": "重置難度",
            "help": "刷圖後要重置成的難度（1-4）。",
        },
        "event_reset.frequency": {
            "label": "重置頻率",
            "help": "刷圖這麼多次之後觸發一次重置。",
        },
    },
    "messages": {
        ", ": "、",
        "LBAS group {n} has target nodes but is not enabled": "第 {n} 基地航空隊有設定目標節點，但沒有出動",
        "LBAS group {n} is enabled but has no target nodes": "第 {n} 基地航空隊已出動，但沒有設定目標節點",
        "Letters, digits and underscores only": "只能用英文字母、數字和底線",
        "Must be 1, 2 or 3": "必須是 1、2 或 3",
        "Must be 1-15 or auto": "必須是 1-15 或 auto",
        "Must be an equipment model id": "必須是裝備型號 ID",
        "Node names: letters, digits and underscores only": "節點名稱只能用英文字母、數字和底線",
        "Node(s) {nodes} appear in both retreat and push-on lists": "節點 {nodes} "
        "同時出現在撤退和強制進擊清單裡",
        "Profile {name} is not in {file}; available: {names}": "{file} 裡沒有設定檔 "
        "{name}；可用的有：{names}",
        "PvP cannot be enabled while the sortie fleet is a combined fleet": "出擊艦隊是聯合艦隊時，不能啟用演習",
        "Repair damage level is higher than the retreat level; retreated ships may not be repaired": "入渠的損傷程度比撤退的高，撤退回來的艦娘可能不會被修理",
        "Ship rotation profiles file not found ({files})": "找不到艦船輪替設定檔（{files}）",
        "Use a map number such as 1-1, E-1 or 2-2-A, or auto": "請填海域編號，例如 1-1、E-1 或 2-2-A，或填 "
        "auto",
        "Use from>to, e.g. A>B": "格式為 起點>目的地，例如 A>B",
        "Use node:True or node:False": "格式為 節點:True 或 節點:False",
        "Use node:formation; formation must be one of: {formations}": "格式為 "
        "節點:陣形，陣形必須是以下之一：{formations}",
        "ammo": "彈藥",
        "bauxite": "鋁土",
        "cannot be an empty string": "不能是空字串",
        "cannot be null": "不能是空值",
        "cannot read {file}: {error}": "無法讀取 {file}：{error}",
        "field {name} cannot be empty": "{name} 欄位不能是空的",
        "format mismatch": "格式不符",
        "fuel": "燃料",
        "item count must be {allowed} (currently {n})": "項目數必須是 {allowed}（目前 {n} 項）",
        'item {index} "{item}": {message}': "第 {index} 項「{item}」：{message}",
        "item {index} must be a string or an integer": "第 {index} 項必須是字串或整數",
        "must be 1-15, auto or null": "必須是 1-15、auto 或停用",
        "must be 4 integers [fuel, ammo, steel, bauxite]": "必須是 4 個整數 [燃料, 彈藥, 鋼材, 鋁土]",
        "must be a JSON object": "必須是 JSON 物件",
        "must be a non-empty string": "必須是非空字串",
        "must be a string": "必須是字串",
        "must be an array": "必須是清單",
        "must be an integer": "必須是整數",
        "must be an integer or a string": "必須是整數或字串",
        "must be at least {min}": "不能小於 {min}",
        "must be at most {max}": "不能大於 {max}",
        "must be one of: {choices}": "必須是以下之一：{choices}",
        "must be true or false": "必須是開或關",
        "rule must be a string": "規則必須是字串",
        "rule must be condition:value:action:module[:extra]; it has {n} fields": "規則格式必須是 "
        "條件:值:動作:模組[:額外]；目前有 "
        "{n} 段",
        "steel": "鋼材",
        "{file}: profile {name} must be a non-empty list of variants": "{file}：設定檔 {name} "
        "必須是非空的清單",
        "{file}: the top level must be an object of profiles": "{file}：最上層必須是以設定檔名稱為鍵的物件",
        "{label} must be an integer": "{label}必須是整數",
        "{label}: this setting is risky": "{label}：這個設定有風險",
    },
}

# ?lang= of the API -> translation (None: the English source)
TRANSLATIONS = {"zh": ZH_TW, "en": None}

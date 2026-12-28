"""Reviewed identifiers and physical blocks of DB61/T 1770—2023, Batch 1 only."""

from .models import EvidenceRecord, PdfLocator


def _block(eid, unit, clause, sections, page, block, bbox, text):
    """Verified against original.pdf, result.zip and normalized/document.json."""
    return EvidenceRecord(
        id=eid,
        unit_id=unit,
        standard_code="DB61/T 1770—2023",
        clause_no=clause,
        document_sha256="cc4aa4ac5046f7225314e9d6d65b7c16b2e4bb31057dd08fa4204b924551b79d",
        result_sha256="18b563eceed509142688858bf57a894a5bfedf07e0c6d70eee6b4e17f0a2aba3",
        release_version=5,
        m7_status="WARNING",
        parser="mineru",
        unit_kind="paragraph",
        section_path=sections,
        source_grade="core",
        fact_status="normative_source",
        quote=text,
        source_text=text,
        span=(0, len(text)),
        locator=PdfLocator(
            physical_page=page,
            page_idx=page - 1,
            block_idx=block,
            block_path=f"/pages/{page - 1}/blocks/{block}",
            bbox=bbox,
        ),
    )


SOURCES = {
    "A112": _block(
        "ev-ec5c7f4e4a80193b",
        "cc4aa4ac-112",
        "7.2.9",
        ("7 拱墙衬砌", "7.2 控制要点"),
        12,
        12,
        (0.09, 0.522, 0.879, 0.556),
        "7.2.9 输送管端部宜连接软管，软管口与浇筑面垂直距离宜控制在 2.2 m 以内，防止混凝土拌合物直接冲击防水板。",
    ),
    "A111": _block(
        "ev-6b8dd7ee50c9ab73",
        "cc4aa4ac-111",
        "7.2.8",
        ("7 拱墙衬砌", "7.2 控制要点"),
        12,
        11,
        (0.091, 0.504, 0.679, 0.519),
        "7.2.8 拱墙混凝土配合比设计宜同时加入硅粉等掺和料及减水剂等外加剂。",
    ),
    "A045": _block(
        "ev-e049941b6937ff40",
        "cc4aa4ac-045",
        "4.4",
        ("4 总则",),
        6,
        2,
        (0.088, 0.133, 0.733, 0.149),
        "4.4 二次衬砌混凝土施工宜采用全液压自动行走、满足分仓布料的整体衬砌台车。",
    ),
    "A101": _block(
        "ev-225070e5228f1dfe",
        "cc4aa4ac-101",
        "7.2.1",
        ("7 拱墙衬砌", "7.2 控制要点"),
        11,
        7,
        (0.113, 0.87, 0.907, 0.904),
        "7.2.1 拱墙衬砌模板台车的长度一般为 9 m～12 m，黄土隧道及平曲线半径小于 1200 m 的隧道台车长度不应大于 9 m。",
    ),
    "A057": _block(
        "ev-3750a4131b6b35d3",
        "cc4aa4ac-057",
        "5.2.5",
        ("5 钢筋加工及安装", "5.2 控制要点"),
        7,
        2,
        (0.114, 0.152, 0.563, 0.167),
        "5.2.5 钢筋安装过程中应防止划伤、刺破、烧伤防水板。",
    ),
    "A024": _block(
        "ev-05300b45e81c7aee",
        "cc4aa4ac-024",
        "1",
        ("1 范围",),
        5,
        4,
        (0.149, 0.287, 0.624, 0.304),
        "本文件适用于新建、改扩建公路隧道二次衬砌施工质量控制。",
    ),
}

# Vocabulary identity only. Citation and relation rules are defined separately.
ENTITIES = {
    "防水板": ("el-ins-21ca0f80fc627bdb", "component", "el-cls-90278bb91aecbef2"),
    "DB61/T 1770—2023 §7.2.9": (
        "el-ins-7cc36e6cb8c8e314",
        "clause",
        "el-cls-2057f17cfe84b427",
    ),
    "拱墙混凝土浇筑": ("el-ins-c5e864884ff3fac8", "process", "el-cls-025f911809de1c5b"),
    "输送管端部软管": (
        "el-ins-eca7fc23d31babed",
        "equipment",
        "el-cls-7bf8bf01c8efb25f",
    ),
    "软管口与浇筑面垂直距离": (
        "el-ins-7867c9db077211f7",
        "parameter",
        "el-cls-f8cafb0d70431791",
    ),
    "混凝土拌合物直接冲击防水板": (
        "el-ins-ea57a865631a6a15",
        "hazard",
        "el-cls-2c3715214091fc8d",
    ),
    "软管口与浇筑面垂直距离上限要求（§7.2.9）": (
        "el-req-657d62cd5ea1bd34",
        "requirement_node",
        "el-cls-65b4db7aaae754c0",
    ),
    "拱墙衬砌软管浇筑常规条件": (
        "el-ins-f39826e5fd7e683f",
        "condition_node",
        "el-cls-8f7427eda92f461c",
    ),
    "2.2 m 以内（<= 2.2 m）": (
        "el-ins-5c30a44ec9360128",
        "quantity_limit_node",
        "el-cls-a1764bdb905890ec",
    ),
    "DB61/T 1770—2023 §7.2.8": (
        "el-ins-c59aa0f16dd8f45f",
        "clause",
        "el-cls-2057f17cfe84b427",
    ),
    "拱墙混凝土配合比设计": (
        "el-ins-a975cf3df4c9bb31",
        "process",
        "el-cls-93a644dbb5d040f9",
    ),
    "硅粉等掺和料": ("el-ins-ebc148241d17d086", "material", "el-cls-4d716b19e5c98896"),
    "减水剂等外加剂": (
        "el-ins-02e48eaebcecfb9d",
        "material",
        "el-cls-e500be0dc7c39632",
    ),
    "拱墙混凝土配合比同时加入掺和料与外加剂要求（§7.2.8）": (
        "el-req-8b2f5962e6a25bce",
        "requirement_node",
        "el-cls-da0e5cb10b9fb8e8",
    ),
    "DB61/T 1770—2023 §4.4": (
        "el-ins-4859dbbe1d2583ee",
        "clause",
        "el-cls-2057f17cfe84b427",
    ),
    "二次衬砌混凝土施工": (
        "el-ins-10ae2294f991380f",
        "process",
        "el-cls-025f911809de1c5b",
    ),
    "整体衬砌台车": ("el-ins-3e3cce88aa307dbf", "equipment", "el-cls-fe245b9e22fb95c7"),
    "全液压自动行走": (
        "el-ins-62032d735c94c935",
        "capability",
        "el-cls-fe1fee9b1c70ac14",
    ),
    "满足分仓布料": (
        "el-ins-aba1c91d64759bc4",
        "capability",
        "el-cls-fe1fee9b1c70ac14",
    ),
    "二次衬砌混凝土施工推荐采用整体衬砌台车要求（§4.4）": (
        "el-req-9852719f1da04ffa",
        "requirement_node",
        "el-cls-e680fe723d7e9386",
    ),
    "DB61/T 1770—2023 §7.2.1": (
        "el-ins-6dacb604df728418",
        "clause",
        "el-cls-2057f17cfe84b427",
    ),
    "拱墙衬砌模板台车": (
        "el-ins-1c09b58a0fd4e8a3",
        "equipment",
        "el-cls-fe245b9e22fb95c7",
    ),
    "拱墙衬砌模板台车的长度": (
        "el-ins-dcd5de7ad2b35bfa",
        "parameter",
        "el-cls-f8cafb0d70431791",
    ),
    "拱墙衬砌模板台车一般工况长度要求（§7.2.1 分支 1）": (
        "el-req-dae354fd38a13331",
        "requirement_node",
        "el-cls-65b4db7aaae754c0",
    ),
    "一般工况（§7.2.1）": (
        "el-ins-748c99f6042550af",
        "condition_node",
        "el-cls-8f7427eda92f461c",
    ),
    "9 m～12 m（一般工况区间）": (
        "el-ins-b44fd32902afecbe",
        "quantity_limit_node",
        "el-cls-a1764bdb905890ec",
    ),
    "拱墙衬砌模板台车特殊工况长度边界（§7.2.1 分支 2·隔离待裁定）": (
        "el-req-78ca21d4d5156b18",
        "requirement_node",
        "el-cls-65b4db7aaae754c0",
    ),
    "黄土隧道及平曲线半径小于 1200 m 的隧道（待裁定隔离边界）": (
        "el-ins-7a4ec69f6723f687",
        "condition_node",
        "el-cls-8f7427eda92f461c",
    ),
    "不应大于 9 m（特殊工况隔离限值）": (
        "el-ins-3bad3e2a562d609c",
        "quantity_limit_node",
        "el-cls-a1764bdb905890ec",
    ),
    "DB61/T 1770—2023 §5.2.5": (
        "el-ins-e18fbfe183174f6d",
        "clause",
        "el-cls-2057f17cfe84b427",
    ),
    "钢筋安装": ("el-ins-2fcf0cb8817b4b61", "process", "el-cls-72088187e927bd45"),
    "划伤": ("el-ins-4c6cccc407b000fb", "hazard", "el-cls-2c3715214091fc8d"),
    "刺破": ("el-ins-80df457f247c32bf", "hazard", "el-cls-2c3715214091fc8d"),
    "烧伤": ("el-ins-9899c8ad01c80428", "hazard", "el-cls-2c3715214091fc8d"),
    "钢筋安装过程中应防止划伤、刺破、烧伤防水板约束（§5.2.5）": (
        "el-req-905107031c783e03",
        "requirement_node",
        "el-cls-973d9959a6f7dd21",
    ),
}

PROPERTIES = {
    "prescribes": ("el-op-56938f1070d34c88", None),
    "constrainsProcess": ("el-op-4233e0f506162377", None),
    "appliesToEquipment": ("el-op-c31bd13bd0e2ae16", None),
    "constrainsParameter": ("el-op-314104af8f6d5618", None),
    "hasOperatingCondition": ("el-op-5ef417938f7627a3", None),
    "hasQuantityLimit": ("el-op-f97584d4157f1b91", None),
    "priorityOver": ("el-op-5fafb7e2fc4307eb", None),
    "recommendsEquipment": ("el-op-33c10d4b3b0816b3", None),
    "hasCapability": ("el-op-80e30052b0457216", None),
    "coRequiresMaterial": ("el-op-f7ca718490c88b21", None),
    "preventsHazard": ("el-op-93cb3ff1e62983a0", None),
    "endangersComponent": ("el-op-57fac1ec83984201", None),
    "protectsComponent": ("el-op-714f29b024174c9b", None),
    "standardCode": ("el-dp-bd492842095b418b", "xsd:string"),
    "clauseNo": ("el-dp-e8230fc7cdb48e35", "xsd:string"),
    "modalityLevel": ("el-dp-e4ca415f2f57adf9", "xsd:string"),
    "modalityRaw": ("el-dp-b093330386d64307", "xsd:string"),
    "polarity": ("el-dp-fb56d63322dd8197", "xsd:string"),
    "coAdditionSemantics": ("el-dp-9bd697bdfa4f8a60", "xsd:string"),
    "representativeExampleRaw": ("el-dp-42a011506cd7249d", "xsd:string"),
    "comparator": ("el-dp-461a846a3b17fe35", "xsd:string"),
    "comparatorRaw": ("el-dp-c71d64e04eac0294", "xsd:string"),
    "numericValue": ("el-dp-cb43256309224bb0", "xsd:decimal"),
    "minValue": ("el-dp-9c800c756e0ad1c5", "xsd:decimal"),
    "maxValue": ("el-dp-6429e82df1425fef", "xsd:decimal"),
    "unit": ("el-dp-41f099c0f02fe07e", "xsd:string"),
    "valueRaw": ("el-dp-ec012df198ea719c", "xsd:string"),
    "conditionKind": ("el-dp-5ba8b0775da072b1", "xsd:string"),
    "conditionRaw": ("el-dp-fe3541cc533bc934", "xsd:string"),
    "conditionLogicStatus": ("el-dp-34f640f77806b0e4", "xsd:string"),
    "isQuarantinedException": ("el-dp-c0a6982aab68ec70", "xsd:boolean"),
}

BRANCH_IDS = {
    ("A112", 1): "cnd-f5a2c215f26194ec",
    ("A111", 1): "cnd-a95bf553ce85470f",
    ("A045", 1): "cnd-296eb80c8693c4c7",
    ("A101", 1): "cnd-2fbe84617ff7bb24",
    ("A101", 2): "cnd-38c32992bfec713c",
    ("A057", 1): "cnd-6326f7011c417776",
}

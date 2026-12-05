import bpy
import os
import json
import math

from ..config import __addon_name__
from ....common.i18n.i18n import i18n, load_dictionary
from bpy.props import *
from ..__init__ import dir_cafter_data, dir_resourcepacks_plans, dir_materials, dir_classification_basis, dir_blend_append, dir_blend_append_5_0, dir_init_main
from .Defs import *
from ..i18n.dictionary import dictionary as _addon_dictionary
# 操作符的 bl_label 在类定义时就要取值；先把本插件的词典并进去，
# 否则 auto_load 导入模块时词典还没加载，标题只能停在英文。
load_dictionary(_addon_dictionary)

# 无 Repeat 手动视差：基础色/PBR/法线分别按自己的帧信息转换 UV。
PARALLAX_VECTOR_PREFIX = "Crafter_parallax_vector_"
# Blender 5.0+ Repeat Zone 视差组；旧版本不加载、不显示、不使用
CPR_GROUP_NAMES = (
    "CPR-视差", "CPR-步进采样", "CPR-二分求值", "CPR-POM插值",
    "CPR-UV初始化", "CPR-动态纹理", "CPR-视线投影", "CPR-Iterations",
    "CPR-Iterations_Binary", "CPR-Depth",
)


def remember_parallax_vector(material, node):
    key = PARALLAX_VECTOR_PREFIX + node.name
    if key in material:
        return
    if node.inputs["Vector"].is_linked:
        link = node.inputs["Vector"].links[0]
        material[key] = link.from_node.name + "|" + link.from_socket.name
    else:
        material[key] = ""


def restore_parallax_vectors(material, nodes, links):
    for key in [k for k in material.keys() if k.startswith(PARALLAX_VECTOR_PREFIX)]:
        node_name = key[len(PARALLAX_VECTOR_PREFIX):]
        node = nodes.get(node_name)
        if node is not None:
            for link in list(node.inputs["Vector"].links):
                links.remove(link)
            source = material[key]
            if source:
                parts = source.split("|", 1)
                if len(parts) == 2:
                    source_node = nodes.get(parts[0])
                    if source_node is not None and parts[1] in source_node.outputs:
                        links.new(source_node.outputs[parts[1]], node.inputs["Vector"])
        try:
            del material[key]
        except Exception:
            pass

lang = bpy.context.preferences.view.language
is_chinese = lang in ("zh_HANS", "zh_HANT")

# WorldImporter 输出目录（tint.json / overlay.json / doubleSided.json 都落在这里）
dir_importer = os.path.join(dir_init_main, "importer")

# ==================== 材质节点组复用 ====================
# 一套 Crafter 材质节点组（CO-/CI-/C- 节点组 + 材质设置物体）由材质库 .blend 导入而来。
# 工程里已经有一套、且用的还是同一个材质库时，Load Material 不再拆了重加载，直接复用：
# 用户对 CI- 组的改动、材质设置面板上的开关都不会被冲掉，重复导入也快得多。
# 已加载的库名记在场景上（随 .blend 保存）；库名对不上、或关键节点组缺件，就退回全量重加载。
material_library_prop = "Crafter_loaded_material_library"
node_groups_use_fake_user = ["C-PBR_Parser", "C-lab_PBR_1.3", "C-old_PBR"]
name_material_settings = "材质设置/Material Settings"

MATERIAL_GROUP_PREFIXES = ("CO-", "CI-", "C-")
OLD_MATERIAL_GROUP_PREFIX = "__Crafter_old_"


def _is_material_group(node_group):
    return bool(node_group and node_group.name.startswith(MATERIAL_GROUP_PREFIXES))


def iter_group_nodes(node_tree):
    """Yield every ShaderNodeGroup in a node tree (not recursive by itself)."""
    if node_tree is None:
        return
    for node in node_tree.nodes:
        if node.type == 'GROUP':
            yield node


def _has_crafter_material_group(material):
    """Return True if material already contains a Crafter CO-/CI-/C- group node.

    Excludes the Material Settings carrier (and FULL_COPY .001 copies), and also
    recognizes temporary __Crafter_old_* group names left when a library swap had
    no same-named replacement for an old classification group.
    """
    if material is None or is_donot_name(material.name) or material.node_tree is None:
        return False
    for node in iter_group_nodes(material.node_tree):
        group = node.node_tree
        if _is_material_group(group) or (
                group is not None and group.name.startswith(OLD_MATERIAL_GROUP_PREFIX)):
            return True
    return False


def find_broken_group_materials():
    """Return materials that still have a Group node pointing at a deleted group.

    This is the corrupted state left by older reloads. It must be detected
    before any full material-library swap: deleting more groups in this state
    makes Blender's depsgraph read freed node trees and crash.
    """
    broken = []
    for material in bpy.data.materials:
        if material.node_tree is None:
            continue
        try:
            for node in iter_group_nodes(material.node_tree):
                if node.node_tree is None:
                    broken.append(material.name)
                    break
        except Exception:
            continue
    return sorted(set(broken))


def _rebind_group_nodes(node_tree, mapping):
    """Point surviving Group nodes at the replacement node groups."""
    if node_tree is None:
        return 0
    count = 0
    for node in iter_group_nodes(node_tree):
        if node.node_tree in mapping:
            replacement = mapping[node.node_tree]
            if replacement is not None:
                node.node_tree = replacement
                count += 1
    return count


def _rebind_all_material_groups(mapping):
    """Rebind every material and every node group, including other scenes' data."""
    count = 0
    for material in bpy.data.materials:
        count += _rebind_group_nodes(material.node_tree, mapping)
    for group in bpy.data.node_groups:
        count += _rebind_group_nodes(group, mapping)
    return count


def _validate_material_groups():
    """Return broken material names after a swap; empty means all references are valid."""
    return find_broken_group_materials()


def _update_all_scene_depsgraphs():
    """Force every scene's view layer to see the new node-group pointers."""
    for scene in bpy.data.scenes:
        for view_layer in scene.view_layers:
            try:
                view_layer.update()
            except Exception:
                pass


def get_material_library_name(context):
    '''
    当前偏好里选中的材质库名；没有有效选择时返回 None
    '''
    try:
        addon_prefs = context.preferences.addons[__addon_name__].preferences
    except Exception:
        return None
    index = addon_prefs.Materials_List_index
    if not (-1 < index < len(addon_prefs.Materials_List)):
        return None
    return addon_prefs.Materials_List[index].name


def get_loaded_material_library(context):
    '''
    工程里上一次加载材质用的库名（从没加载过则返回空串）
    '''
    try:
        return str(context.scene.get(material_library_prop, "") or "")
    except Exception:
        return ""


def set_loaded_material_library(context, library_name):
    '''
    记录本次加载用的材质库名，供下次判定能否复用
    '''
    try:
        context.scene[material_library_prop] = str(library_name)
    except Exception as ex:
        warn_log(f"记录材质库名失败: {ex}")


def material_setup_missing(context):
    '''
    列出复用所需的东西里缺哪些（返回空列表 = 可以复用）。
    只查后续流程真正会取用的：C-PBR_Parser、当前 PBR 解析器组、至少一个 CI- 分类组。
    材质设置物体（面板载体）不在必查项里：它缺失时由 Load Material 在同一次 load 中补上。
    '''
    missing = []
    for name in node_groups_use_fake_user:
        if name not in bpy.data.node_groups:
            missing.append(name)
    try:
        parser_name = "C-" + context.preferences.addons[__addon_name__].preferences.PBR_Parser
        if parser_name not in bpy.data.node_groups and parser_name not in missing:
            missing.append(parser_name)
    except Exception:
        pass
    if not any(node_group.name.startswith("CI-") for node_group in bpy.data.node_groups):
        missing.append("CI-*")
    return missing


def can_reuse_material_setup(context):
    '''
    工程里是否已有一套能直接复用的材质节点组：库名与上次加载一致，且关键节点组齐全。
    return: (是否可复用, 说明) —— 说明可直接进日志
    '''
    library_name = get_material_library_name(context)
    if library_name is None:
        return (False, "没有选中材质库")
    loaded_name = get_loaded_material_library(context)
    if loaded_name != library_name:
        return (False, f"材质库已切换（{loaded_name or '未记录'} → {library_name}）")
    missing = material_setup_missing(context)
    if missing:
        return (False, "缺少 " + "、".join(missing))
    return (True, f"复用工程内已有的材质节点组（{library_name}）")


def _build_local_material_settings_object(mat):
    '''用工程内新建的空网格承载材质设置材质，避免直接 append 库里的载体物体带入 Scene.001。'''
    mesh = bpy.data.meshes.get(name_material_settings)
    if mesh is None:
        mesh = bpy.data.meshes.new(name_material_settings)
    mesh.materials.clear()
    if mat is not None:
        mesh.materials.append(mat)
    obj = bpy.data.objects.get(name_material_settings)
    if obj is None:
        obj = bpy.data.objects.new(name_material_settings, mesh)
    else:
        obj.data = mesh
    obj.active_material_index = 0
    return obj


def _remove_material_settings_carrier():
    '''移除旧的材质设置载体物体、孤立网格与材质，腾出原名避免重载生成 .001。'''
    old_obj = bpy.data.objects.get(name_material_settings)
    if old_obj is not None:
        old_mesh = old_obj.data if old_obj.type == 'MESH' else None
        try:
            bpy.data.objects.remove(old_obj, do_unlink=True)
        except Exception:
            pass
        if old_mesh is not None and old_mesh.users == 0:
            try:
                bpy.data.meshes.remove(old_mesh)
            except Exception:
                pass
    old_mat = bpy.data.materials.get(name_material_settings)
    if old_mat is not None:
        try:
            bpy.data.materials.remove(old_mat, do_unlink=True)
        except Exception:
            pass


def _snapshot_non_shader_datablocks():
    return {
        "scenes": set(bpy.data.scenes),
        "collections": set(bpy.data.collections),
        "worlds": set(bpy.data.worlds),
        "palettes": set(bpy.data.palettes),
        "linestyles": set(bpy.data.linestyles),
    }


def _cleanup_pulled_scene_datablocks(before_state):
    '''兜底：若第三方材质库只提供同名物体且物体上挂着跨场景驱动器，清掉被顺带拉进来的 Scene.001 等数据块。'''
    extra_scenes = [s for s in bpy.data.scenes if s not in before_state["scenes"]]
    extra_collections = [c for c in bpy.data.collections if c not in before_state["collections"]]
    settings_obj = bpy.data.objects.get(name_material_settings)
    if settings_obj is not None:
        remove_Crafter_time(settings_obj)
        anim_data = settings_obj.animation_data
        if anim_data is not None and extra_scenes:
            extra_scene_set = set(extra_scenes)
            for fcurve in list(anim_data.drivers):
                drv = getattr(fcurve, "driver", None)
                if drv is None:
                    continue
                if any(
                    t.id in extra_scene_set
                    for var in drv.variables
                    for t in var.targets
                ):
                    anim_data.drivers.remove(fcurve)
        for coll in extra_collections:
            if settings_obj.name in coll.objects:
                coll.objects.unlink(settings_obj)
    for sc in extra_scenes:
        if len(bpy.data.scenes) > 1:
            try:
                bpy.data.scenes.remove(sc, do_unlink=True)
            except Exception:
                pass
    for coll in extra_collections:
        if coll.users == 0:
            try:
                bpy.data.collections.remove(coll)
            except Exception:
                pass
    for key in ("worlds", "palettes", "linestyles"):
        data_coll = getattr(bpy.data, key, None)
        if data_coll is None:
            continue
        for block in [b for b in data_coll if b not in before_state[key]]:
            if block.users == 0:
                try:
                    data_coll.remove(block)
                except Exception:
                    pass


def ensure_material_settings_object(context):
    '''
    把材质设置物体挂进它自己的集合（已在集合里时只刷新隐藏状态，并确保不挂时间驱动器）
    '''
    obj = bpy.data.objects.get(name_material_settings)
    if obj is None:
        return
    remove_Crafter_time(obj)
    if name_material_settings in bpy.data.collections:
        collection = bpy.data.collections[name_material_settings]
    else:
        collection = bpy.data.collections.new(name=name_material_settings)
    if context.scene is not None and collection.name not in context.scene.collection.children:
        context.scene.collection.children.link(collection)
    if collection not in obj.users_collection:
        collection.objects.link(obj)
    obj.hide_viewport = True
    obj.hide_render = True


def ensure_material_library_settings_object(context, library_name):
    '''Return the settings object, appending it only if its groups are absent.

    Callers with CI/CO groups already loaded must accept a full, force_reload
    Load Material instead: appending the object afterwards duplicates CI groups.
    None tells panel callers to take that full reload path.
    '''
    obj = bpy.data.objects.get(name_material_settings)
    if obj is None:
        existing_mat = bpy.data.materials.get(name_material_settings)
        if existing_mat is not None:
            obj = _build_local_material_settings_object(existing_mat)
        else:
            if library_name is None or any(
                    group.name.startswith(("CI-", "CO-", "C-")) for group in bpy.data.node_groups):
                return None
            blend_material_dir = os.path.join(dir_materials, library_name + ".blend")
            before_state = _snapshot_non_shader_datablocks()
            loaded_from_material = False
            with bpy.data.libraries.load(blend_material_dir, link=False) as (data_from, data_to):
                if name_material_settings in data_from.materials:
                    data_to.materials = [name_material_settings]
                    loaded_from_material = True
                elif name_material_settings in data_from.objects:
                    data_to.objects = [name_material_settings]
            if loaded_from_material:
                settings_mat = bpy.data.materials.get(name_material_settings)
                if settings_mat is not None:
                    obj = _build_local_material_settings_object(settings_mat)
            else:
                _cleanup_pulled_scene_datablocks(before_state)
                obj = bpy.data.objects.get(name_material_settings)
    ensure_material_settings_object(context)
    return obj


def material_settings_object_for_panel(context):
    obj = ensure_material_library_settings_object(context, get_material_library_name(context))
    if obj is None:
        # CI-only imports omit this object. Rebuild materials and append the
        # object with CI groups in one load, rather than creating CI-*.001.
        if bpy.ops.crafter.load_material(force_reload=True) != {'FINISHED'}:
            return None
        obj = bpy.data.objects.get(name_material_settings)
    return obj


@trace_operation("重载材质库", detail=lambda context, library_name, **kwargs: dict(library=library_name, directory=dir_materials))
def reload_material_setup(context, library_name, include_settings=False):
    '''
    全量重加载材质节点组：删掉工程里旧的 CO-/CI-/C- 节点组与材质设置物体，
    再从 append.blend 与指定材质库 .blend 直接导入 CI/CO，嵌套 C- 组随依赖导入。
    include_settings: 面板需要的设置物体必须与 CI/CO 在同一次 load 中加载，避免重名组。
    library_name: 材质库名（dir_materials 下去掉 .blend 的文件名）
    '''
    # 已经损坏的文件不能再走“先删后补”：空 Group 节点会让 Blender 5.3
    # 在 build_materials 里读已释放的 node tree。先拒绝，交由调用方报告。
    broken = find_broken_group_materials()
    if broken:
        raise RuntimeError(
            "材质文件里已有 Group 节点丢失节点组（%d 个材质）：%s"
            % (len(broken), ", ".join(broken[:8]))
        )

    # 两阶段替换：
    # 1) 旧组先改临时名，不删；
    # 2) 加载新组，保持原文件名；
    # 3) 所有材质/节点组重绑到新组；
    # 4) 验证没有空 Group，最后才删旧组。
    old_groups = [g for g in bpy.data.node_groups if _is_material_group(g)]
    old_names = {g: g.name for g in old_groups}
    for index, node_group in enumerate(old_groups):
        node_group.name = "%s%d_%s" % (OLD_MATERIAL_GROUP_PREFIX, index, old_names[node_group])

    # 设置物体/材质也必须先让出原名，否则 append 会生成 .001。
    # 它只用于材质面板，先移除不会影响已经导入的物体。
    _remove_material_settings_carrier()

    # 导入 C- 节点组；旧组已改名，原来的名字现在都是空的。
    node_groups_missing = [name for name in node_groups_use_fake_user if name not in bpy.data.node_groups]
    if node_groups_missing:
        with bpy.data.libraries.load(dir_blend_append, link=False) as (data_from, data_to):
            data_to.node_groups = [name for name in data_from.node_groups if name in node_groups_missing]
    for name in node_groups_use_fake_user:
        if name in bpy.data.node_groups:
            bpy.data.node_groups[name].use_fake_user = True
    add_node_group_if_not_exists(names_Crafter_Moving_texture)
    add_node_group_if_not_exists([CULL_GROUP_NAME])

    blend_material_dir = os.path.join(dir_materials, library_name + ".blend")
    before_state = _snapshot_non_shader_datablocks() if include_settings else None
    loaded_settings_from_material = False
    with bpy.data.libraries.load(blend_material_dir, link=False) as (data_from, data_to):
        data_to.node_groups = [name for name in data_from.node_groups
                               if name.startswith(("CI-", "CO-"))]
        if include_settings:
            # 优先只加载材质设置材质并在本地建载体物体：库里的载体物体可能挂着指向库内 Scene
            # 的时间驱动器，直接 append 物体会把库里的 Scene 作为 Scene.001 一并拉进当前工程。
            if name_material_settings in data_from.materials:
                data_to.materials = [name_material_settings]
                loaded_settings_from_material = True
            elif name_material_settings in data_from.objects:
                data_to.objects = [name_material_settings]
    if include_settings:
        if loaded_settings_from_material:
            settings_mat = bpy.data.materials.get(name_material_settings)
            if settings_mat is not None:
                _build_local_material_settings_object(settings_mat)
        else:
            _cleanup_pulled_scene_datablocks(before_state)
    else:
        for group in data_to.node_groups:
            if group is not None:
                group.use_fake_user = True

    # 按原始名字建立 旧组→新组 映射。新库没提供的组保留旧组，避免制造空引用。
    new_by_name = {
        g.name: g for g in bpy.data.node_groups
        if _is_material_group(g) and not g.name.startswith(OLD_MATERIAL_GROUP_PREFIX)
    }
    mapping = {}
    unresolved = []
    for old_group in old_groups:
        original = old_names[old_group]
        new_group = new_by_name.get(original)
        if new_group is not None and new_group != old_group:
            mapping[old_group] = new_group
        else:
            unresolved.append(original)

    rebound = _rebind_all_material_groups(mapping)
    info_log("材质库替换", "重绑节点组", rebound=rebound, unresolved=len(unresolved))

    # 任何材质仍有空 Group 就不能删旧组；旧组留在临时名下，至少文件不会变成空引用。
    still_broken = _validate_material_groups()
    if still_broken:
        raise RuntimeError(
            "材质库替换后仍有 Group 节点为空（%d 个材质），已保留旧节点组：%s"
            % (len(still_broken), ", ".join(still_broken[:8]))
        )

    # 重绑完成，旧组没有用户后再删除；有遗留用户就保留临时组，避免再次破坏文件。
    _update_all_scene_depsgraphs()
    for old_group in old_groups:
        old_group.use_fake_user = False
        if old_group.users == 0:
            bpy.data.node_groups.remove(old_group)
    ensure_material_settings_object(context)

    # 让所有 scene 的 depsgraph 都看到新引用，减少 5.3 跨场景 stale 指针。
    _update_all_scene_depsgraphs()

# ==================== 加载材质 ====================

def get_double_sided_cull_setting(context):
    '''
    双面几何背面剔除的开关与目录。
    开关关闭时返回 (False, "")，调用方据此跳过 doubleSided.json 的读取。
    return: (是否启用, WorldImporter 输出目录)
    '''
    try:
        addon_prefs = context.preferences.addons[__addon_name__].preferences
    except Exception:
        return (False, "")
    return (bool(getattr(addon_prefs, "doubleSidedBackfaceCull", True)), dir_importer)

# ========== 提取的分类数据加载函数 ==========
@trace_operation("load_classification_data")
def load_classification_data(addon_prefs):
    '''
    从分类基础目录加载所有 JSON 分类文件，规范化合并并编译为结构化分类规则。
    组的值可以是字典（单条目）或字典列表（条目间 OR）；多文件同名组的条目按加载顺序拼接。
    addon_prefs: 插件偏好设置，从中获取当前选中的分类基础文件夹名称
    return: 编译后的规则列表（见 Defs.compile_classification_list）
    '''
    classification_folder_name = addon_prefs.Classification_Basis_List[addon_prefs.Classification_Basis_List_index].name
    classification_folder_dir = os.path.join(dir_classification_basis, classification_folder_name)
    classification_raw = {}   # 组名 -> [条目, ...]
    for filename in os.listdir(classification_folder_dir):
        file_path = os.path.join(classification_folder_dir, filename)
        if filename.endswith(".json"):
            try:
                with open(file_path, 'r', encoding='utf-8') as file:
                    data = json.load(file)
                    for group_name, group in data.items():
                        entries = group if isinstance(group, list) else [group]
                        for entry in entries:
                            if isinstance(entry, dict):
                                classification_raw.setdefault(group_name, []).append(entry)
            except Exception:
                log_exception("分类规则读取失败，跳过文件", "加载分类规则", path=file_path)
    debug_log("分类规则加载完成", "加载分类规则", directory=classification_folder_dir, groups=len(classification_raw))
    return compile_classification_list(classification_raw)

# ========== 提取的单材质处理函数 ==========
@trace_operation("处理单个材质", level="DEBUG", detail=lambda material, *args, **kwargs: dict(material=material.name))
def process_single_material(material, context, classification_list, imported_by_crafter=False, folder_search=None,
                            addon_prefs=None):
    '''
    处理单个材质：扫描 TEX_IMAGE 节点识别基础色/PBR贴图，构建 CI- 节点组，
    装配 PBR 解析器，连接法向和 PBR 贴图。
    material:             要处理的材质
    context:             Blender 上下文
    classification_list: 分类规则列表（来自 load_classification_data）
    imported_by_crafter: 是否由 Crafter 导入触发（True=保留已有贴图节点不重新从文件查找PBR）
    folder_search:       面板按钮路径的"去基础色贴图文件夹找 PBR/法向"开关：
                         None  = 导入路径，按 imported_by_crafter 的既定判据走
                                 （非 Crafter 材质会先删掉已有的后缀节点，再从文件夹整体重找）；
                         True/False = 面板路径，材质里已有的法向/PBR 节点一律保留不动，
                                 只在这个值为 True 时去文件夹补上缺的那张。
    '''
    if material is None or is_donot_name(material.name):
        return
    node_tree_material = material.node_tree
    if node_tree_material is None:
        return
    if addon_prefs is None:
        addon_prefs = context.preferences.addons[__addon_name__].preferences
    nodes = node_tree_material.nodes
    links = node_tree_material.links
    # 面板路径（folder_search 非 None）：已有的法向/PBR 一律保留，开关只决定缺的那张要不要去找；
    # 导入路径（folder_search 为 None）：必须在建新 CI 节点前判定材质是否已挂有 CO-/CI-/C- 组
    # （如 FULL_COPY 场景生成的 .001 材质），命中时同样保留既有贴图节点，避免 images.remove 误删共享贴图。
    manual = folder_search is not None
    already_crafted = imported_by_crafter or _has_crafter_material_group(material)
    keep_existing = True if manual else already_crafted

    if bpy.app.version >= (4, 2, 0):
        material.volume_intersection_method = 'ACCURATE'
        material.displacement_method = "BOTH"

    # 双面几何背面剔除：开启时按 doubleSided.json 判定该材质是否使用双面几何，
    # 命中则打开 EEVEE 剔除（渲染 + 阴影）并把 CI 组的 Cycles 背面剔除输入写 1。
    # 注意：必须等下面的 CI- 组建好之后再调用（由 _apply_ds_cull 在两个 return 前触发）。
    _ds_enabled, _ds_dir = get_double_sided_cull_setting(context)

    def _apply_ds_cull():
        '''CI- 组建好后按 doubleSided.json 应用背面剔除（两条分支各自触发）'''
        if not _ds_enabled:
            return
        try:
            apply_double_sided_backface_cull(material, _ds_dir)
        except Exception as ex:
            warn_log(f"双面几何背面剔除失败 [{material.name}]: {ex}")

    node_tex_base = None
    if material.name.startswith("color#"):
        node_biomeTex = None
        nodes_wait_remove = []
        material.displacement_method = "BOTH"
        for node in nodes:
            if node.type == "OUTPUT_MATERIAL":
                if node.target == "EEVEE":
                    node_output_EEVEE = node
                if node.target == "ALL":
                    node.target = "EEVEE"
                    node_output_EEVEE = node
                if node.target == "CYCLES":
                    nodes_wait_remove.append(node)
            if node.type == "BSDF_PRINCIPLED":
                nodes_wait_remove.append(node)
            if node.type == "GROUP":
                if node.node_tree is None:
                    nodes_wait_remove.append(node)
                else:
                    if node.node_tree.name.startswith("Crafter-biomeTex"):
                        node_biomeTex = node
        for node in nodes_wait_remove:
            nodes.remove(node)

        node_output_Cycles = nodes.new(type="ShaderNodeOutputMaterial")
        node_output_Cycles.target = "CYCLES"
        node_output_Cycles.location = (node_output_EEVEE.location.x, node_output_EEVEE.location.y - 160)

        group_CI = nodes.new(type="ShaderNodeGroup")
        group_CI.location = (node_output_EEVEE.location.x - 200, node_output_EEVEE.location.y)
        real_name = fuq_bl_dot_number(material.name)
        if len(real_name) > len_color_jin:
            last_mao_index = real_name.rfind(':')
            real_block_name = real_name[last_mao_index + 1:]
            find_CI_group(group_CI=group_CI, real_block_name=real_block_name, classification_list=classification_list)
        else:
            group_CI.node_tree = bpy.data.node_groups["CI-"]
        if "Base Color" in group_CI.inputs:
            group_CI.inputs["Base Color"].default_value = [float(material.name[6:10]), float(material.name[11:15]), float(material.name[16:20]), 1]
        link_CI_output(group_CI=group_CI, node_output_EEVEE=node_output_EEVEE, node_output_Cycles=node_output_Cycles, links=links, material=material)
        link_biome_tex(node_biomeTex=node_biomeTex, group_CI=group_CI, links=links)
        tint = get_material_tint(material)
        try:
            apply_tint(group_CI=group_CI, nodes=nodes, links=links, tint=tint)
        except Exception as ex:
            warn_log(f"apply_tint 失败 [{material.name}]: {ex}")
        add_node_parser(group_CI=group_CI, nodes=nodes, links=links, addon_prefs=addon_prefs,
                        has_pbr_texture=False)
        _apply_ds_cull()
        return

    nodes_wait_remove = []
    real_block_name = None
    node_tex_normal = None
    node_tex_PBR = None
    node_biomeTex = None
    node_output_EEVEE = None
    # 先收齐本材质(不含 overlay 帧)的贴图候选，再整份一起判角色：
    # 只有存在同名的无后缀贴图时，_n/_s/_a 才算 PBR/法向贴图；孤立的后缀贴图
    # （如资源包里只有 polaroids_a.png）本身就是基础色，不能按后缀吃成 PBR。
    texture_candidates = [node for node in nodes
                          if node.type == "TEX_IMAGE" and node.image is not None
                          and not in_overlay_frame(node)]
    candidate_roles = texture_node_roles(texture_candidates)
    for node in nodes:
        # overlay 帧内的贴图/节点属于叠加层，不参与基础色扫描（也不能被删）
        if in_overlay_frame(node):
            continue
        role_texture = candidate_roles.get(node)
        if role_texture is not None:
            if role_texture == TEX_ROLE_NORMAL:
                if keep_existing:
                    node_tex_normal = node
                else:
                    bpy.data.images.remove(node.image)
                    nodes_wait_remove.append(node)
            elif role_texture == TEX_ROLE_PBR:
                if keep_existing:
                    # 有 _a 用 _a，否则用 _s（原实现 _a 覆盖 _s，这里按文件名择优，与扫描顺序无关）
                    if node_tex_PBR is None:
                        node_tex_PBR = node
                    elif fuq_bl_dot_number(node.image.name).endswith("_a.png"):
                        node_tex_PBR = node
                else:
                    bpy.data.images.remove(node.image)
                    nodes_wait_remove.append(node)
            else:
                # 基础色：第一张当基础色并统一为最近邻采样，其余候选节点删掉
                if node_tex_base is not None:
                    nodes_wait_remove.append(node)
                else:
                    node.interpolation = "Closest"
                    # 孤立后缀贴图当基础色时，它之前可能已按 PBR 被设成 Non-Color
                    # （add_node_pbr 会改），这里纠正回 sRGB，否则基础色会发暗
                    try:
                        if node.image.colorspace_settings.name == "Non-Color":
                            node.image.colorspace_settings.name = "sRGB"
                    except Exception:
                        pass
                    node_tex_base = node
        if node.type == "OUTPUT_MATERIAL":
            if node.target == "EEVEE":
                node_output_EEVEE = node
            if node.target == "ALL":
                node.target = "EEVEE"
                node_output_EEVEE = node
            if node.target == "CYCLES":
                nodes_wait_remove.append(node)
        if node.type == "GROUP":
            if node.node_tree is None:
                nodes_wait_remove.append(node)
            else:
                if node.node_tree.name.startswith("Crafter-biomeTex"):
                    node_biomeTex = node
    # 分类取值：优先材质名的完整名（如 minecraft:block/oak_leaves；CTM 材质去掉 @ 后缀后
    # 得到原材质名）。名字超过 63 字节时 Blender 侧是截断名，这里从节点帧里读回完整名
    # （见 Defs.store_full_material_name），否则贴图名等尾部信息会丢。
    full_material_name = get_full_material_name(material) or material.name
    if ":" in material.name:
        real_block_name = material_base_name(full_material_name)
    elif node_tex_base is not None:
        real_block_name = texture_base_name(fuq_bl_dot_number(node_tex_base.image.name))
    else:
        real_block_name = material_base_name(full_material_name)
    if real_block_name is None:
        return
    for node in nodes_wait_remove:
        nodes.remove(node)
    node_output_Cycles = nodes.new(type="ShaderNodeOutputMaterial")
    node_output_Cycles.target = "CYCLES"
    node_output_Cycles.location = (node_output_EEVEE.location.x, node_output_EEVEE.location.y - 160)
    try:
        from_node = node_output_EEVEE.inputs[0].links[0].from_node
        if from_node.type == "BSDF_PRINCIPLED" and material.name not in donot:
            nodes.remove(from_node)
    except:
        pass
    group_CI = nodes.new(type="ShaderNodeGroup")
    # 给输出前面的 overlay Mix 链留位置: 有 overlay 时基础 CI 与 Mix 链按同一步长左移
    # (CI -> Mix1 -> ... -> 输出的左边缘间距统一为 overlay_mix_step)
    overlay_frames = find_overlay_frames(nodes, material)
    overlay_count = len(overlay_frames)
    ci_offset_x = overlay_mix_step * (overlay_count + 1) if overlay_count > 0 else 200.0
    group_CI.location = (node_output_EEVEE.location.x - ci_offset_x,
                         node_output_EEVEE.location.y)
    find_CI_group(group_CI=group_CI, real_block_name=real_block_name, classification_list=classification_list)
    link_CI_output(group_CI=group_CI, node_output_EEVEE=node_output_EEVEE, node_output_Cycles=node_output_Cycles, links=links, material=material)
    # 按 CI- 组的输出接口名决定这个材质的剔除（见 Defs.CI_CULL_OUTPUT_*）：有 → 开，没有 → 关
    sync_CI_culling(material, count=True)
    link_biome_tex(node_biomeTex=node_biomeTex, group_CI=group_CI, links=links)
    tint = get_material_tint(material)
    try:
        apply_tint(group_CI=group_CI, nodes=nodes, links=links, tint=tint)
    except Exception as ex:
        warn_log(f"apply_tint 失败 [{material.name}]: {ex}")
    if manual:
        # 只补缺：已有哪一类就保留哪一类，开关开着的才去文件夹找缺的那张
        want_normal = bool(folder_search) and node_tex_normal is None
        want_pbr = bool(folder_search) and node_tex_PBR is None
        if node_tex_base is not None and (want_normal or want_pbr):
            node_new_normal, node_new_PBR = load_normal_and_PBR(
                node_tex_base=node_tex_base, nodes=nodes, links=links,
                want_normal=want_normal, want_pbr=want_pbr, keep_moving_texture=True)
            if node_tex_normal is None:
                node_tex_normal = node_new_normal
            if node_tex_PBR is None:
                node_tex_PBR = node_new_PBR
    elif not already_crafted:
        node_tex_normal, node_tex_PBR = load_normal_and_PBR(node_tex_base=node_tex_base, nodes=nodes, links=links)
    # 贴图确定后再建解析器：没有法向/PBR 贴图且偏好没开"始终添加"时跳过，改写成默认常量
    has_pbr_texture = node_tex_normal is not None or node_tex_PBR is not None
    node_C_PBR_Parser = add_node_parser(group_CI=group_CI, nodes=nodes, links=links,
                                      addon_prefs=addon_prefs,
                                      has_pbr_texture=has_pbr_texture)
    link_base_normal_PBR(node_tex_base=node_tex_base, group_CI=group_CI, links=links, node_C_PBR_Parser=node_C_PBR_Parser, node_tex_normal=node_tex_normal, node_tex_PBR=node_tex_PBR)
    if node_tex_base is not None:
        nodes.active = node_tex_base
    # overlay 图层：帧内建 CI/Parser，并用 Mix Shader 按层盖到基础表面上
    try:
        process_overlay_frames(material, nodes, links, group_CI,
                               node_output_EEVEE, node_output_Cycles, classification_list,
                               frames=overlay_frames, addon_prefs=addon_prefs)
    except Exception as ex:
        warn_log(f"overlay 处理失败 [{material.name}]: {ex}")

    # 材质加载完成后按 Principled Alpha 的真实来源决定透明阴影：
    # Crafter 默认把 Alpha 接到不透明贴图上，EEVEE 仍会因此走透明阴影，
    # 在 shadow pass 里把 POM 也求值一遍。只有证明 Alpha 全 1 才关闭。
    try:
        if material.use_transparent_shadow and material_alpha_is_all_one(material):
            material.use_transparent_shadow = False
    except Exception:
        pass

    # 最后一步：CI- 组与 overlay 帧里的 CI 节点都已就位，再按双面几何清单应用剔除
    _apply_ds_cull()


# ========== overlay 图层加载 ==========

def _clear_overlay_generated_nodes(nodes, frame):
    '''
    清掉 overlay 帧内上一次 Load Material 生成的节点（CI/Parser/Mix Shader），
    保留贴图/动态纹理/biomeTex，保证重复加载材质幂等。
    '''
    wait_remove = []
    for node in nodes:
        if node.parent != frame:
            continue
        if node.type == "GROUP":
            tree = node.node_tree
            if tree is None or tree.name.startswith("CI-") or tree.name.startswith("C-PBR_Parser"):
                wait_remove.append(node)
        elif node.bl_idname == "ShaderNodeMixShader":
            wait_remove.append(node)
    for node in wait_remove:
        try:
            nodes.remove(node)
        except:
            pass

def _overlay_frame_pbr_textures(nodes, frame):
    '''
    取 overlay 帧内的法向/PBR 贴图节点（角色判定同基础层：整帧贴图一起判，
    只有存在同名的无后缀贴图时 _n/_s/_a 才算 PBR/法向）
    '''
    texture_nodes = [node for node in nodes
                     if node.parent == frame and node.type == "TEX_IMAGE" and node.image is not None]
    return (texture_node_by_role(texture_nodes, TEX_ROLE_NORMAL),
            texture_node_by_role(texture_nodes, TEX_ROLE_PBR))

def _remove_overlay_mix_nodes(nodes):
    '''
    清掉上一轮建在输出节点前面的 overlay Mix 链（按自定义属性标记识别）
    '''
    wait_remove = []
    for node in nodes:
        if node.bl_idname != "ShaderNodeMixShader":
            continue
        try:
            if node.get("Crafter_overlay_mix"):
                wait_remove.append(node)
        except Exception:
            pass
    for node in wait_remove:
        try:
            nodes.remove(node)
        except:
            pass

def _apply_overlay_layout_shift(material, nodes, new_shift):
    '''
    根据 overlay 图层数把"其他节点"(贴图/帧/群组等; 输出节点与链上的 CI/Parser/Mix、
    biomeTex 除外)左移 new_shift，给输出节点前面的 Mix 链让位。位移量记在材质属性
    Crafter_overlay_shift 上，重复加载时按差值位移，不会越移越偏。
    '''
    try:
        old_shift = float(material.get("Crafter_overlay_shift", 0.0) or 0.0)
    except Exception:
        old_shift = 0.0
    delta = new_shift - old_shift
    if abs(delta) > 1e-6:
        for node in nodes:
            if node.parent is not None:
                continue
            if node.type == "OUTPUT_MATERIAL":
                continue
            if node.type == "GROUP" and node.node_tree is not None and (
                    node.node_tree.name.startswith("CI-") or
                    node.node_tree.name.startswith("C-PBR_Parser") or
                    node.node_tree.name.startswith("Crafter-biomeTex")):
                continue
            if node.bl_idname == "ShaderNodeMixShader":
                continue
            # 剔除组的位置由 _insert_cull_group 单独决定，不能被 overlay 布局左移。
            if node.get(CULL_GROUP_PROP):
                continue
            node.location = (node.location.x - delta, node.location.y)
    material["Crafter_overlay_shift"] = new_shift

def process_overlay_frames(material, nodes, links, group_CI,
                           node_output_EEVEE, node_output_Cycles, classification_list,
                           frames=None, addon_prefs=None):
    '''
    overlay 图层加载：
    - 每个 overlay 帧按 label 里的完整材质名分类建 CI（挂在帧内），帧内贴图接 CI 的
      Base Color 与 C-PBR_Parser。
    - 再用 Mix Shader 按层序把各层 CI 的 Surface 输出叠到基础 CI 表面上：
        A = 上一层结果（首层为基础 CI 输出），B = 本层 CI 输出，Fac = 本层基础色贴图 Alpha。
    - overlay CI 的 Alpha 输入故意不接（保持默认 1）：CI 内部已经用 Alpha 把 Transparent
      混进 Surface 输出，若再接一遍会二次乘 alpha（颜色 a²、还会透出背景）；透明度统一由
      外层 Mix 控制即为标准 alpha-over。
    - 帧内 CI 与基础 CI 同一 x 列（parser 随之对齐），各层 CI/Parser 各成一条竖列。
    - Mix 链建在输出节点前面（最上层离输出最近，其余依次向左，纵向微调对齐插座）；
      其他节点按层数左移让位，位移量记录在材质属性上，重复加载按差值位移不会漂移。
    - 可重复调用：先清掉上一轮的 Mix 链与帧内 CI/Parser 再重建。
    '''
    if frames is None:
        frames = find_overlay_frames(nodes, material)
    if not frames:
        # Most imported materials have no overlay. Only undo layout/mix state
        # when overlay frames from a previous load have actually been removed.
        if material.get("Crafter_overlay_shift"):
            _remove_overlay_mix_nodes(nodes)
            _apply_overlay_layout_shift(material, nodes, 0.0)
        return
    if group_CI is None:
        return
    _remove_overlay_mix_nodes(nodes)
    # 按 overlay 数量把其他节点左移, 给输出节点前面的 Mix 链让位(记录差值, 重复加载不漂移)
    _apply_overlay_layout_shift(material, nodes, overlay_layout_shift(nodes, frames=frames))

    # 每个输出目标一条链: (CI 输出名, 输出节点, overlay 终点插座)
    # Cycles 有剔除组时，Mix 链接到剔除组的输入（剔除组放在整条 Mix 链之后）
    targets = []
    if node_output_EEVEE is not None and "EEVEE-Surface" in group_CI.outputs:
        targets.append(("EEVEE-Surface", node_output_EEVEE, node_output_EEVEE.inputs["Surface"]))
    if node_output_Cycles is not None and "Cycles-Surface" in group_CI.outputs:
        cull_input = overlay_cull_input(material)
        end_socket = cull_input if cull_input is not None else node_output_Cycles.inputs["Surface"]
        targets.append(("Cycles-Surface", node_output_Cycles, end_socket))
    if not targets:
        return
    chain = {name: group_CI.outputs[name] for name, _, _ in targets}

    for seq, (index, name, frame) in enumerate(frames, start=1):
        _clear_overlay_generated_nodes(nodes, frame)
        node_tex = overlay_frame_base_texture(nodes, frame)
        if node_tex is None:
            continue

        node_CI = nodes.new(type="ShaderNodeGroup")
        node_CI.parent = frame
        # 与基础 CI 同 x 列(帧无父帧, 直接相减得到帧内相对 x), parser 随之对齐
        node_CI.location = (group_CI.location.x - frame.location.x, node_tex.location.y)
        find_CI_group(group_CI=node_CI,
                      real_block_name=material_base_name(name),
                      classification_list=classification_list)
        tint = get_overlay_tint(material, index)
        if "Base Color" in node_CI.inputs:
            links.new(node_tex.outputs["Color"], node_CI.inputs["Base Color"])

        try:
            apply_tint(group_CI=node_CI, nodes=nodes, links=links, tint=tint)
        except Exception as ex:
            warn_log(f"apply_tint 失败 [overlay {name}]: {ex}")

        node_tex_normal, node_tex_PBR = _overlay_frame_pbr_textures(nodes, frame)
        node_parser = add_node_parser(group_CI=node_CI, nodes=nodes, links=links, parent=frame,
                                      addon_prefs=addon_prefs,
                                      has_pbr_texture=(node_tex_normal is not None or node_tex_PBR is not None))
        link_base_normal_PBR(node_tex_base=None, group_CI=node_CI, links=links,
                             node_C_PBR_Parser=node_parser,
                             node_tex_normal=node_tex_normal, node_tex_PBR=node_tex_PBR)

        for surface_name, output_node, end_socket in targets:
            if surface_name not in node_CI.outputs:
                continue
            mix_node = nodes.new(type="ShaderNodeMixShader")
            mix_node["Crafter_overlay_mix"] = 1   # 标记: 便于重复加载时清理
            mix_node.label = "Crafter-overlay"
            # 输出节点前面: 最上层离输出最近, 其余依次向左(其他节点已按层数左移让位);
            # 纵向略微下移, 让 Mix 的输出插槽与输出节点的 Surface 插槽齐平
            mix_node.location = (output_node.location.x - overlay_mix_step * (len(frames) - seq + 1),
                                 output_node.location.y - overlay_mix_y_offset)
            links.new(node_tex.outputs["Alpha"], mix_node.inputs[0])
            links.new(chain[surface_name], mix_node.inputs[1])
            links.new(node_CI.outputs[surface_name], mix_node.inputs[2])
            for old_link in list(end_socket.links):
                links.remove(old_link)
            links.new(mix_node.outputs[0], end_socket)
            chain[surface_name] = mix_node.outputs[0]
    # Mix 链建好后重新布局一次（剔除组要放到 Mix 下方，避免连线交叉）。
    layout_material_nodes(material, nodes, group_CI, node_output_Cycles)

# ========== 提取的为物体加载材质的函数（供外部调用，假设 C-PBR_Parser 已存在）==========
def load_material_for_object(context, obj):
    '''
    为指定物体加载材质：遍历物体的所有材质调用 process_single_material，
    然后将物体加入 MCMTS/Crafter MCMTS 集合、记录 Crafter 时间戳、设置 PBR 解析器。
    与 bpy.ops.crafter.load_material() 操作符不同，此函数跳过 reload_all 和用户交互检查，
    专为程序化调用设计（如 Item 导入完成后自动加载材质）。
    context: Blender 上下文
    obj:     目标物体
    '''
    addon_prefs = context.preferences.addons[__addon_name__].preferences
    classification_list = load_classification_data(addon_prefs)
    for mat in obj.data.materials:
        process_single_material(mat, context, classification_list, imported_by_crafter=False,
                                addon_prefs=addon_prefs)
    add_to_mcmts_collection(object=obj, context=context)
    add_to_crafter_mcmts_collection(object=obj, context=context)
    if addon_prefs.Add_Crafter_time_On_Import:
        add_Crafter_time(obj=obj)
    bpy.ops.crafter.set_pbr_parser()

def _needs_transform_apply(obj):
    if tuple(obj.scale) != (1.0, 1.0, 1.0):
        return True
    mode = getattr(obj, "rotation_mode", "XYZ")
    if mode == "QUATERNION":
        return tuple(obj.rotation_quaternion) != (1.0, 0.0, 0.0, 0.0)
    if mode == "AXIS_ANGLE":
        return float(obj.rotation_axis_angle[0]) != 0.0
    return tuple(obj.rotation_euler) != (0.0, 0.0, 0.0)


class VIEW3D_OT_CrafterLoadMaterial(bpy.types.Operator):
    bl_label = "Load Material"
    bl_idname = "crafter.load_material"
    bl_description = "Load Material"
    bl_options = {"REGISTER", "UNDO"}

    # 忽略工程里已有的材质节点组，强制从材质库重加载（面板上的 Reload 按钮）
    force_reload: BoolProperty(name="Force Reload",
                               description="Ignore the material node groups already in this project and reload them from the material library",
                               default=False)# type: ignore
    # 由导入流程调用（世界导入的自动加载 / 导入物品）：不理会面板上的"查找PBR贴图"开关
    from_import: BoolProperty(name="From Import",
                              description="Called by the import flow: ignore the Search PBR preference, import behaviour stays unchanged",
                              default=False,
                              options={'HIDDEN'})# type: ignore

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True
        return any(obj.type == "MESH" for obj in context.selected_objects)

    @trace_operation("加载材质", detail=lambda self, context: dict(from_import=self.from_import, force_reload=self.force_reload, selected_objects=len(context.selected_objects)))
    def execute(self, context: bpy.types.Context):

        info_log("准备加载材质", "加载材质")
        addon_prefs = context.preferences.addons[__addon_name__].preferences
        reset_CI_cull_stats()

        # 旧版本 reload 留下的空 Group 节点在 5.3 的 build_materials 里会直接崩溃。
        # 这种文件不能继续删组/重载，先中止并把坏材质报出来。
        broken_materials = find_broken_group_materials()
        if broken_materials:
            message = "材质里有丢失的 Group 节点组（%d 个材质）：%s" % (
                len(broken_materials), ", ".join(broken_materials[:8]))
            warn_log("材质加载中止", "材质损坏", count=len(broken_materials),
                     materials=broken_materials[:20])
            self.report({'WARNING'}, message)
            return {"CANCELLED"}

        bpy.ops.crafter.reload_all()
        if not (-1 < addon_prefs.Materials_List_index and addon_prefs.Materials_List_index < len(addon_prefs.Materials_List)):
            warn_log("取消加载：未选择有效材质库", "加载材质", library_index=addon_prefs.Materials_List_index)
            return {"CANCELLED"}
        include_selected = not self.from_import and not self.force_reload
        make_true_object_mode(context)
        # 仅手动点击"加载"时才对具有非零旋转或非 1 缩放的选中网格执行变换应用；
        # 自动导入自身已完成变换处理，强制重载材质库（Reload）也不应改动当前选中的无关物体。
        if include_selected and any(
                _needs_transform_apply(obj)
                for obj in context.selected_objects
                if obj.type == "MESH" and not is_donot_name(obj.name)):
            bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        # 工程里已有一套同库的材质节点组就直接复用，只有换库/缺件/强制重加载才拆了重来。
        # 材质设置物体（面板载体）缺失时也要补：随 CI/CO 在同一次 load 里加载，否则导入后
        # 第一次打开材质面板会触发一次全量重载（工程材质越多越慢）。
        library_name = get_material_library_name(context)
        reusable, reason = can_reuse_material_setup(context)
        needs_settings = name_material_settings not in bpy.data.objects
        if self.force_reload or not reusable or needs_settings:
            if self.force_reload:
                reason = f"强制重加载材质节点组（{library_name}）"
            elif needs_settings and reusable:
                reason = f"补载材质设置物体（{library_name}）"
            info_log(f'重加载材质节点组：{reason}', '加载材质', library=library_name, action='reload')
            # 两阶段替换：旧组先改名保留，新组加载并重绑所有材质后才删旧组。
            # include_settings 恒为 True：设置物体必须和 CI/CO 同一次 load，避免生成 CI-*.001
            try:
                reload_material_setup(context, library_name, include_settings=True)
            except RuntimeError as ex:
                warn_log("材质库重载中止", "材质损坏", error=str(ex))
                self.report({'WARNING'}, str(ex))
                return {"CANCELLED"}
            set_loaded_material_library(context, library_name)
        else:
            info_log(reason, '加载材质', library=library_name, action='reuse')
            ensure_material_settings_object(context)
        # 获取分类依据规则
        classification_list = load_classification_data(addon_prefs)
        # 应用 Parsed_Normal_Strength
        bpy.ops.crafter.set_parsed_normal_strength()

        for_collection = []
        crafted_material_names = set()
        # 多 scene 时 context.scene 只覆盖当前场景；FULL_COPY 复制出的场景里材质名会变成 .001，
        # 不在 Crafter_mcmts 名单内，这里只补收已经挂有 CO-/CI-/C- 组的 Crafter 材质，避免误伤普通材质。
        for scene in bpy.data.scenes:
            for mcmt in getattr(scene, "Crafter_mcmts", []):
                if mcmt is not None and not is_donot_name(mcmt.name) and mcmt.name not in for_collection:
                    for_collection.append(mcmt.name)
            for mcmt in getattr(scene, "Crafter_crafter_mcmts", []):
                if mcmt is not None and not is_donot_name(mcmt.name):
                    crafted_material_names.add(mcmt.name)
            for obj in scene.objects:
                if obj.type != "MESH" or obj.data is None or is_donot_name(obj.name):
                    continue
                for mat in obj.data.materials:
                    if _has_crafter_material_group(mat):
                        crafted_material_names.add(mat.name)
                        if mat.name not in for_collection:
                            for_collection.append(mat.name)
        # 仅手动点击"加载"时将选中物体的材质纳入遍历合集（自动导入与强制重载不触碰当前选中的无关物体）
        if include_selected:
            for obj in context.selected_objects:
                if obj.type == "MESH" and obj.data is not None and not is_donot_name(obj.name):
                    for mat in obj.data.materials:
                        if mat is not None and not is_donot_name(mat.name) and mat.name not in for_collection:
                            for_collection.append(mat.name)
        # 面板按钮路径按"查找PBR贴图"开关决定要不要去文件夹补缺；导入路径的判据保持不变
        folder_search = None if self.from_import else bool(addon_prefs.Search_PBR_On_Load)
        info_log("材质处理计划", "加载材质", count=len(for_collection), library=library_name,
                 folder_search=folder_search, include_selected=include_selected)
        # 遍历材质合集
        for name_material in for_collection:
            material = bpy.data.materials.get(name_material)
            if material is None:
                continue
            imported_by_crafter = (
                name_material in crafted_material_names
                or _has_crafter_material_group(material)
            )
            process_single_material(material, context, classification_list, imported_by_crafter, folder_search,
                                    addon_prefs=addon_prefs)
        # 仅手动点击"加载"时将选中物体的材质登记进合集并按偏好挂时间驱动
        if include_selected:
            for obj in context.selected_objects:
                if obj.type == "MESH" and not is_donot_name(obj.name):
                    add_to_mcmts_collection(object=obj, context=context)
                    add_to_crafter_mcmts_collection(object=obj, context=context)
                    if addon_prefs.Add_Crafter_time_On_Import:
                        add_Crafter_time(obj=obj)
                
        if self.from_import:
            # Each new base/overlay parser already has its defaults; only the
            # shared child parser needs rewiring, without another material walk.
            ensure_pbr_parser_group(addon_prefs)
        else:
            bpy.ops.crafter.set_pbr_parser()

        # 逐材质在加载时就同步过了，这里只汇总日志（不再全量扫描）
        cull_stats = get_CI_cull_stats()
        push_log(f'[接口驱动剔除] 本次处理 {cull_stats["scanned"]} 个材质: '
                 f'{CI_CULL_OUTPUT_RENDER} → {cull_stats["render"]} 个开背面剔除, '
                 f'{CI_CULL_OUTPUT_SHADOW} → {cull_stats["shadow"]} 个开阴影剔除', 'INFO')

        return {'FINISHED'}


# ==================== 加载视差 ====================

class VIEW3D_OT_CrafterLoadParallax(bpy.types.Operator):
    bl_label = i18n("Load Parallax")
    bl_idname = "crafter.load_parallax"
    bl_description = " "
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)
    
    def draw(self, context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences

        layout = self.layout
        layout.label(text=i18n("Parallax Settings"))

        col = layout.column(align=True)
        col.prop(addon_prefs, "Parallax_Iterations", text=i18n("Iterations"))
        col.prop(addon_prefs, "Parallax_Depth", text=i18n("Depth"))
        col.prop(addon_prefs, "Parallax_Smooth", text=i18n("Smooth"))

        row = col.row(align=True)
        row.prop(addon_prefs, "Parallax_Guess_Height", text=i18n("Guess Height"))
        if addon_prefs.Parallax_Guess_Height:
            row.prop(addon_prefs, "Parallax_Guess_Height_Scale", text=i18n("Scale"))

        col.prop(addon_prefs, "Parallax_Use_POM_Interpolation", text=i18n("POM Interpolation"))

        row = col.row()
        row.enabled = not addon_prefs.Parallax_Use_POM_Interpolation
        row.prop(addon_prefs, "Parallax_Refine_Steps", text=i18n("Binary Steps"))
        if bpy.app.version >= (5, 0, 0):
            layout.prop(addon_prefs, "Parallax_Use_Repeat_Zone", text=i18n("Use Repeat Zone"))

    def execute(self, context: bpy.types.Context):

        info_log('加载视差', '加载视差')
        addon_prefs = context.preferences.addons[__addon_name__].preferences
        # 贴图可能刚解码/替换过，清掉上一次的 alpha 判断缓存
        clear_alpha_all_one_cache()

        bpy.ops.crafter.remove_parallax()
        if context.active_object:
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        # 导入CP-节点组（手动展开路径；Repeat 失败时也靠它回退）
        add_node_group_if_not_exists(["CP-矢量变换","CP-Iterations","CP-Depth","CP-UV初始化","CP-动态纹理","CP-步进采样","CP-二分求值","CP-POM插值","CP-视线投影"])
        # Blender 5.0+ 才加载 Repeat Zone 组；旧版本连文件都不碰
        use_repeat_zone = (bpy.app.version >= (5, 0, 0)
                           and bool(getattr(addon_prefs, "Parallax_Use_Repeat_Zone", True)))
        if use_repeat_zone:
            if not os.path.exists(dir_blend_append_5_0):
                warn_log("找不到 append_5.0.blend，Repeat Zone 视差回退手动展开")
                use_repeat_zone = False
            else:
                add_node_group_if_not_exists(list(CPR_GROUP_NAMES), blend_path=dir_blend_append_5_0)
                missing_cpr = [name for name in CPR_GROUP_NAMES if name not in bpy.data.node_groups]
                if missing_cpr:
                    warn_log(f"Repeat Zone 视差节点组缺失，回退手动展开: {missing_cpr}")
                    use_repeat_zone = False
        # 开始遍历
        for_collection = []
        for mcmt in context.scene.Crafter_mcmts:
            for_collection.append(mcmt.name)
        # 遍历材质合集
        for name_material in for_collection:
            material = bpy.data.materials[name_material]
            node_tree_material = material.node_tree
            if node_tree_material == None:
                continue
            if material.name.startswith("color#"):
                continue
            nodes = node_tree_material.nodes
            links = node_tree_material.links
            have_loaded_material = False
            # 遍历并寻找关键节点
            node_tex_base = None
            node_tex_normal = None
            node_tex_PBR = None
            # 贴图角色：整份材质(不含 overlay 帧)一起判，只有存在同名的无后缀贴图时
            # _n/_s/_a 才算 PBR/法向（孤立的后缀贴图是基础色）
            texture_candidates = [tex_node for tex_node in nodes
                                  if tex_node.type == "TEX_IMAGE" and tex_node.image is not None
                                  and not in_overlay_frame(tex_node)]
            candidate_roles = texture_node_roles(texture_candidates)
            for node in nodes:
                # overlay 帧内的节点属于叠加层，不参与视差的基底/贴图查找
                if in_overlay_frame(node):
                    continue
                role_texture = candidate_roles.get(node)
                if role_texture == TEX_ROLE_NORMAL:
                    node_tex_normal = node
                elif role_texture == TEX_ROLE_PBR:
                    # 有 _a 用 _a，否则用 _s（与扫描顺序无关）
                    if node_tex_PBR is None:
                        node_tex_PBR = node
                    elif fuq_bl_dot_number(node.image.name).endswith("_a.png"):
                        node_tex_PBR = node
                elif role_texture == TEX_ROLE_BASE and node_tex_base is None:
                    node_tex_base = node
                if node.type == "GROUP":
                    have_loaded_material = True
            if not have_loaded_material:
                continue
            if node_tex_base == None or node_tex_normal == None:# 若没有基础纹理或没有法向纹理，则跳过
                continue
            # 查看法线贴图alpha是否存在视差信息
            not_parallax = is_alpha_channel_all_one(node_tex_normal)
            if not_parallax:
                if addon_prefs.Parallax_Guess_Height:
                    base_as_height = True
                else:
                    continue
            else:
                base_as_height = False

            iterations = addon_prefs.Parallax_Iterations
            smooth = addon_prefs.Parallax_Smooth

            info_base = node_moving_tex_info(node_tex_base)
            info_normal = node_moving_tex_info(node_tex_normal)
            info_PBR = node_moving_tex_info(node_tex_PBR)

            # 统一的“手动展开”视差路径：基础色/法向/ PBR 共用同一份最终 UV，
            # 再按各自动态纹理的帧偏移映射回去。
            height_tex = node_tex_base if base_as_height else node_tex_normal
            height_info = info_base if base_as_height else info_normal
            height_out = "Color" if base_as_height else "Alpha"
            height_scale = addon_prefs.Parallax_Guess_Height_Scale if base_as_height else 1
            use_pom_interp = addon_prefs.Parallax_Use_POM_Interpolation
            refine_steps = 0 if use_pom_interp else addon_prefs.Parallax_Refine_Steps
            # 纯步进（二分 0 次）时 CPR-视差 没有对应的“步进 UV”输出，回退手动展开
            use_repeat_for_material = use_repeat_zone and (use_pom_interp or refine_steps > 0)

            final_uv = None
            node_frame = None
            base_row = 1
            used_repeat = False
            if use_repeat_for_material:
                try:
                    final_uv, node_frame, base_row = creat_normal_parallax_repeat(
                        node_tex_height=height_tex,
                        iterations=iterations,
                        refine_steps=refine_steps,
                        smooth=smooth,
                        info_moving=height_info,
                        nodes=nodes,
                        links=links,
                        height_output=height_out,
                        gusess_scale=height_scale,
                        depth=addon_prefs.Parallax_Depth,
                        target_info=info_normal,
                        layout_info=info_base,
                        use_pom=use_pom_interp,
                    )
                    used_repeat = final_uv is not None
                except Exception as ex:
                    warn_log(f"Repeat Zone 视差失败，回退手动展开: {ex}")
                    final_uv = None
            if final_uv is None:
                final_uv, node_frame, base_row = creat_normal_parallax_new(
                    node_tex_height=height_tex,
                    iterations=iterations,
                    refine_steps=refine_steps,
                    smooth=smooth,
                    info_moving=height_info,
                    nodes=nodes,
                    links=links,
                    height_output=height_out,
                    gusess_scale=height_scale,
                    depth=addon_prefs.Parallax_Depth,
                    target_info=info_normal,
                    layout_info=info_base,
                    use_pom=use_pom_interp,
                )
            if final_uv is not None:
                targets = [
                    (node_tex_base, info_base),
                    (node_tex_normal, info_normal),
                ]
                if node_tex_PBR is not None:
                    targets.append((node_tex_PBR, info_PBR))
                for index, (target, target_info) in enumerate(targets):
                    remember_parallax_vector(material, target)
                    if used_repeat:
                        # Repeat 框在左边；动态纹理映射节点不挂进框，放到贴图左侧，
                        # 避免把框撑大后和已有动态纹理节点重叠，也避免被二次偏移到最左边
                        map_parent = None
                        map_location = (height_tex.location.x - 500,
                                        height_tex.location.y - 220 - index * 160)
                    else:
                        map_parent = node_frame
                        map_location = (height_tex.location.x - 1700,
                                        height_tex.location.y - 220 - index * 160)
                    uv = parallax_map_uv(
                        nodes, links, final_uv, target_info,
                        map_parent, map_location,
                    )
                    links.new(uv, target.inputs["Vector"])
            continue

        # 初始化/导入后再次写入全局参数，防止 append 默认值未生效
        set_parallax_globals(addon_prefs.Parallax_Iterations, addon_prefs.Parallax_Depth)

        return {'FINISHED'}

# ==================== 去除视差 ====================

class VIEW3D_OT_CrafterRemoveParallax(bpy.types.Operator):
    bl_label = "Remove Parallax"
    bl_idname = "crafter.remove_parallax"
    bl_description = " "
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):

        info_log('移除视差', '移除视差')
        addon_prefs = context.preferences.addons[__addon_name__].preferences
        
        bpy.ops.crafter.reload_all()
        if context.active_object:
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        # 先清理材质里的 CP 节点，最后再删 CP 节点组，避免 node_tree 变成已删除的指针
        # 开始遍历
        for_collection = []
        for mcmt in context.scene.Crafter_mcmts:
            for_collection.append(mcmt.name)
        # 遍历材质合集
        for name_material in for_collection:
            try:
                material = bpy.data.materials[name_material]
            except:
                continue
            node_tree_material = material.node_tree
            if node_tree_material == None:
                continue
            if material.name.startswith("color#"):
                continue
            nodes = node_tree_material.nodes
            links = node_tree_material.links

            node_frames = []
            node_frame_Bump = None
            node_CI = None
            node_C_PBR_Parser = None
            nodes_wait_delete = []
            for node in nodes:
                if in_overlay_frame(node):
                    continue
                if node.type == "FRAME":
                    if node.label.startswith("Crafter-视差"):
                        node_frames.append(node)
                        nodes_wait_delete.append(node)
                    elif node.label == "Crafter-凹凸":
                        node_frame_Bump = node
                        nodes_wait_delete.append(node)
                elif node.type == "GROUP":
                    if node.node_tree != None:
                        if node.node_tree.name.startswith(("CP-", "CPR-")):
                            nodes_wait_delete.append(node)
                        if node.node_tree.name.startswith("CI-"):
                            node_CI = node
                        if node.node_tree.name == "C-PBR_Parser":
                            node_C_PBR_Parser = node
            for node in nodes:
                if in_overlay_frame(node):
                    continue
                if node_frames and node.parent in node_frames:
                    nodes_wait_delete.append(node)
                    continue
                if node_frame_Bump != None:
                    if node.parent == node_frame_Bump:
                        nodes_wait_delete.append(node)
                        continue
                    
                if node.type == "GROUP":
                    if node.node_tree == None:
                        nodes_wait_delete.append(node)
            for node in dict.fromkeys(nodes_wait_delete):
                nodes.remove(node)

            restore_parallax_vectors(material, nodes, links)

            if node_CI != None and node_C_PBR_Parser !=None:
                for inpupt in node_CI.inputs:
                    if inpupt.name == "Parsed Normal":
                        links.new(node_C_PBR_Parser.outputs["Parsed Normal"], inpupt)

        # 材质里的 CP/CPR 节点已经清理完，最后再删节点组
        node_delete = []
        for group in bpy.data.node_groups:
            if group.name.startswith(("CP-", "CPR-")):
                node_delete.append(group)
        for group in node_delete:
            bpy.data.node_groups.remove(group)

        return {'FINISHED'}
    
# ==================== 设置视差深度 ====================

class VIEW3D_OT_CrafterSetParallaxDepth(bpy.types.Operator):
    bl_label = "Set Parallax Depth"
    bl_idname = "crafter.set_parallax_depth"
    bl_description = " "
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences
        
        set_parallax_globals(addon_prefs.Parallax_Iterations, addon_prefs.Parallax_Depth)
        
        return {'FINISHED'}

# ==================== 设置PBR解析器 ====================

class VIEW3D_OT_CrafterSetPBRParser(bpy.types.Operator):
    bl_label = "Set PBR Parser"
    bl_idname = "crafter.set_pbr_parser"
    bl_description = " "
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences

        ensure_pbr_parser_group(addon_prefs)

        for name_material in context.scene.Crafter_mcmts:
            material = bpy.data.materials[name_material.name]
            node_tree_material = material.node_tree
            if node_tree_material is None:
                continue
            for node in node_tree_material.nodes:
                if node.type == "GROUP" and node.node_tree is not None:
                    if node.node_tree.name == "C-PBR_Parser":
                        apply_default_pbr_to_parser_node(node, addon_prefs)
        return {'FINISHED'}

class VIEW3D_OT_CrafterMaterialPanel(bpy.types.Operator):
    bl_label = "Material Panel"
    bl_idname = "crafter.material_panel"
    bl_description = "Show Material Panel"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return name_material_settings in bpy.data.objects or can_reuse_material_setup(context)[0]

    def parse_panel_name(self, node_name):
        prefix = "C-Panel-"
        if not node_name.startswith(prefix):
            return None
        name_part = node_name[len(prefix):]
        if "/" in name_part:
            cn_name, en_name = name_part.split("/", 1)
            return cn_name if is_chinese else en_name
        return name_part

    def find_on_off_inputs(self, node_tree, socket_type):
        on_output = None
        off_output = None
        on_index = None
        off_index = None
        for inner_node in node_tree.nodes:
            if inner_node.type == 'GROUP_INPUT':
                for idx, output in enumerate(inner_node.outputs):
                    if output.type == socket_type:
                        if output.name == "On":
                            on_output = output
                            on_index = idx
                        elif output.name == "Off":
                            off_output = output
                            off_index = idx
                break
        return on_output, off_output, on_index, off_index

    def get_float_interface_range(self, node_tree, output_index):
        '''从节点组接口读取第 output_index 个输出项（FLOAT 类型）的自定义范围与子类型。

        Blender 4.2+ 的接口定义在 node_tree.interface.items_tree 中；
        未设置范围时 Blender 返回 ±FLT_MAX（约 3.4e38），视为无范围。
        返回 (min_value, max_value, subtype)，无有效范围时前两个为 None。
        '''
        try:
            if node_tree is None or node_tree.interface is None:
                return None, None, None
            out_index = 0
            for item in node_tree.interface.items_tree:
                if getattr(item, 'item_type', None) != 'SOCKET':
                    continue
                if getattr(item, 'in_out', None) != 'OUTPUT':
                    continue
                if out_index != output_index:
                    out_index += 1
                    continue
                if getattr(item, 'socket_type', '') in ('FLOAT', 'VALUE', 'NodeSocketFloat'):
                    subtype = getattr(item, 'subtype', 'NONE') or 'NONE'
                    min_value = getattr(item, 'min_value', None)
                    max_value = getattr(item, 'max_value', None)
                    if min_value is None or max_value is None:
                        return None, None, subtype
                    if not (math.isfinite(min_value) and math.isfinite(max_value)):
                        return None, None, subtype
                    # 接口未设置范围时的默认 ±FLT_MAX，视为无范围
                    if abs(min_value) > 1e30 or abs(max_value) > 1e30:
                        return None, None, subtype
                    if min_value >= max_value:
                        return None, None, subtype
                    return float(min_value), float(max_value), subtype
                break
        except Exception:
            pass
        return None, None, None

    def scan_panels(self, obj):
        panels = []
        for mat in obj.data.materials:
            if mat.use_nodes:
                for node in mat.node_tree.nodes:
                    has_node_tree = hasattr(node, 'node_tree') and node.node_tree is not None
                    if node.type == 'GROUP' and has_node_tree:
                        node_tree = node.node_tree
                        if node_tree.name.startswith("C-Panel-"):
                            panel_name = self.parse_panel_name(node_tree.name)
                            if panel_name:
                                panel_data = {
                                    'name': panel_name,
                                    'node_tree_name': node_tree.name,
                                    'outputs': []
                                }
                                group_output_node = None
                                for inner_node in node_tree.nodes:
                                    if inner_node.type == 'GROUP_OUTPUT':
                                        group_output_node = inner_node
                                        break
                                if group_output_node is None:
                                    continue
                                for i, input_socket in enumerate(group_output_node.inputs):
                                    if input_socket.type == 'INT':
                                        continue
                                    if input_socket.type == 'SHADER' and not input_socket.links:
                                        continue
                                    if i >= len(node.outputs):
                                        continue
                                    on_output, off_output, on_index, off_index = self.find_on_off_inputs(node_tree, input_socket.type)
                                    output_data = {
                                        'name': input_socket.name,
                                        'socket_type': input_socket.type,
                                        'on_index': on_index,
                                        'off_index': off_index,
                                        'output_index': i
                                    }
                                    if input_socket.links:
                                        link = input_socket.links[0]
                                        from_socket = link.from_socket
                                        if from_socket.node.type == 'MIX' and from_socket.node.bl_idname in ['ShaderNodeMixShader', 'ShaderNodeMix']:
                                            mix_node = from_socket.node
                                            output_data['is_switch'] = True
                                            output_data['switch_state'] = True
                                            output_data['use_on'] = True
                                            if hasattr(mix_node, 'inputs') and len(mix_node.inputs) > 0:
                                                factor_input = mix_node.inputs[0]
                                                if hasattr(factor_input, 'default_value'):
                                                    output_data['mix_factor'] = factor_input.default_value
                                                else:
                                                    output_data['mix_factor'] = 0.0
                                            else:
                                                output_data['mix_factor'] = 0.0
                                        else:
                                            output_data['is_switch'] = True
                                            output_data['switch_state'] = False
                                            output_data['mix_factor'] = 0.0
                                            if from_socket == on_output:
                                                output_data['use_on'] = True
                                            elif from_socket == off_output:
                                                output_data['use_on'] = False
                                            else:
                                                output_data['use_on'] = True
                                    else:
                                        output_data['is_switch'] = False
                                        output_data['switch_state'] = False
                                        output_data['mix_factor'] = 0.0
                                        output_data['use_on'] = True
                                        if input_socket.type in ('FLOAT', 'VALUE'):
                                            output_data['float_value'] = input_socket.default_value
                                            min_v, max_v, subtype = self.get_float_interface_range(node_tree, i)
                                            output_data['float_subtype'] = subtype or 'NONE'
                                            if min_v is not None and max_v is not None:
                                                output_data['float_min'] = min_v
                                                output_data['float_max'] = max_v
                                                output_data['has_float_range'] = True
                                        elif input_socket.type in ('COLOR', 'RGBA'):
                                            output_data['color_value'] = list(input_socket.default_value)
                                        elif input_socket.type == 'VECTOR':
                                            output_data['vector_value'] = list(input_socket.default_value)
                                    panel_data['outputs'].append(output_data)
                                if panel_data['outputs']:
                                    panels.append(panel_data)
        return panels

    def invoke(self, context, event):
        obj = material_settings_object_for_panel(context)
        if obj is None:
            self.report({'ERROR'}, "Material Settings object not found")
            return {'CANCELLED'}

        panels = self.scan_panels(obj)
        if not panels:
            self.report({'INFO'}, "No Crafter-Panel nodes found")
            return {'CANCELLED'}

        scene = context.scene
        scene.Crafter_panels.clear()
        scene.Crafter_panels_index = 0
        for panel_data in panels:
            panel_item = scene.Crafter_panels.add()
            panel_item.name = panel_data['name']
            panel_item.node_tree_name = panel_data['node_tree_name']
            for output_data in panel_data['outputs']:
                output_item = panel_item.outputs.add()
                output_item.name = output_data['name']
                output_item.socket_type = output_data['socket_type']
                output_item.is_switch = output_data['is_switch']
                output_item.switch_state = output_data['switch_state']
                output_item.mix_factor = output_data['mix_factor']
                on_index = output_data.get('on_index', -1)
                output_item.on_index = on_index if on_index is not None else -1
                off_index = output_data.get('off_index', -1)
                output_item.off_index = off_index if off_index is not None else -1
                output_item.output_index = output_data.get('output_index', -1)
                output_item.use_on = output_data.get('use_on', True)
                if 'float_value' in output_data:
                    # float_value 是动态 IDProperty，范围由 apply_float_ui_range 经 id_properties_ui 设置
                    output_item["float_value"] = output_data['float_value']
                output_item.float_subtype = output_data.get('float_subtype', 'NONE')
                if 'float_min' in output_data:
                    output_item.float_min = output_data['float_min']
                if 'float_max' in output_data:
                    output_item.float_max = output_data['float_max']
                if 'has_float_range' in output_data:
                    output_item.has_float_range = output_data['has_float_range']
                if 'float_value' in output_data:
                    # 范围/步进只写一次；draw 每帧不再重写动态 IDProperty 的 UI 数据
                    self.apply_float_ui_range(output_item)
                # 开关项缺少 On/Off 接口：不渲染开关控件，面板顶部显示错误提示
                if output_item.is_switch and (output_item.on_index < 0 or output_item.off_index < 0):
                    panel_item.on_off_missing = True
                if 'color_value' in output_data:
                    output_item.color_value = output_data['color_value']
                if 'vector_value' in output_data:
                    output_item.vector_value = output_data['vector_value']
        
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        from ..config import __addon_name__
        addon_prefs = context.preferences.addons[__addon_name__].preferences
        
        layout = self.layout
        scene = context.scene
        panels = scene.Crafter_panels
        
        # 页码和名称（最上面，居中）
        if len(panels) > 0:
            current_panel = panels[scene.Crafter_panels_index]
            panel_name = current_panel.name
            if "/" in panel_name:
                cn_name, en_name = panel_name.split("/", 1)
                panel_name = cn_name if is_chinese else en_name
            
            row = layout.row()
            row.alignment = 'CENTER'
            row.label(text=f"{panel_name} [{scene.Crafter_panels_index + 1}/{len(panels)}]", translate=False)
        
        # 翻页按钮和 operator（左右分开，中间有间隔）
        if len(panels) > 0:
            row = layout.row()
            # 左翻页 25%
            split = row.split(factor=1/3)
            split.operator("crafter.panel_prev", text="", icon='TRIA_LEFT')
            split2 = split.split(factor=1/2)
            split2.operator("crafter.material_shader_panel", text="", icon='MATERIAL')
            split2.operator("crafter.panel_next", text="", icon='TRIA_RIGHT')
        
        # 高级模式开关
        row = layout.row()
        row.prop(addon_prefs, "Advanced_Switch_Mode", text="Advanced Switch Mode")
        
        # 面板内容
        if len(panels) > 0:
            layout.separator()
            
            # 当前面板内容
            panel = current_panel
            if panel.on_off_missing:
                layout.label(text="No On/Off interface found", icon="ERROR")
            for output in panel.outputs:
                row = layout.row(align=True)
                display_name = output.name
                if "/" in display_name:
                    cn_name, en_name = display_name.split("/", 1)
                    display_name = cn_name if is_chinese else en_name
                
                # 使用 split 创建布局
                if addon_prefs.Advanced_Switch_Mode:
                    # 高级模式：三列布局（名称 + Alpha开关 + 数值）
                    split = row.split(factor=0.4)
                    split.label(text=display_name)
                    
                    split2 = split.split(factor=0.15)
                    # Alpha 开关列（缺少 On/Off 接口时不渲染开关）
                    if output.is_switch and not (output.on_index < 0 or output.off_index < 0):
                        split2.prop(output, "switch_state", text="")
                    else:
                        split2.label(text="")
                else:
                    # 普通模式：两列布局（名称 + 数值）
                    split2 = row.split(factor=0.4)
                    split2.label(text=display_name)
                
                # 第三列（高级模式）或第二列（普通模式）：混合系数、On/Off 开关或数值
                if output.is_switch:
                    if output.on_index < 0 or output.off_index < 0:
                        pass  # 不显示开关控件，面板顶部已有错误提示
                    elif output.switch_state:
                        split2.prop(output, "mix_factor", text="", slider=True)
                    else:
                        split2.prop(output, "use_on", text="")
                else:
                    if output.socket_type in ('FLOAT', 'VALUE'):
                        # float_value 是动态 IDProperty，prop 须用 '["..."]' 自定义属性语法；
                        # 与原节点组显示一致：FACTOR 类接口显示滑块，其余保持数字框
                        split2.prop(output, '["float_value"]', text="", slider=(output.float_subtype == 'FACTOR'))
                    elif output.socket_type in ('COLOR', 'RGBA'):
                        split2.prop(output, "color_value", text="")
                    elif output.socket_type == 'VECTOR':
                        split2.prop(output, "vector_value", text="")

    def execute(self, context: bpy.types.Context):
        scene = context.scene
        panels = scene.Crafter_panels

        for panel in panels:
            # 通过名称直接获取节点树
            if panel.node_tree_name not in bpy.data.node_groups:
                continue
            node_tree = bpy.data.node_groups[panel.node_tree_name]
            
            # 找到输入节点和输出节点
            group_input = None
            group_output = None
            for node in node_tree.nodes:
                if node.type == 'GROUP_INPUT':
                    group_input = node
                elif node.type == 'GROUP_OUTPUT':
                    group_output = node
            
            if group_input is None or group_output is None:
                continue
            
            links = node_tree.links
            
            # 删除除输入/输出节点外的所有节点
            nodes_to_remove = [node for node in node_tree.nodes if node not in (group_input, group_output)]
            for node in nodes_to_remove:
                node_tree.nodes.remove(node)
            
            # 根据用户编辑结果重新连接
            for output in panel.outputs:
                if output.output_index < 0 or output.output_index >= len(group_output.inputs):
                    continue
                
                output_socket = group_output.inputs[output.output_index]
                
                if output.is_switch:
                    # 开关类型
                    if output.on_index < 0 or output.off_index < 0:
                        continue
                    if output.on_index >= len(group_input.outputs) or output.off_index >= len(group_input.outputs):
                        continue
                    
                    on_socket = group_input.outputs[output.on_index]
                    off_socket = group_input.outputs[output.off_index]
                    socket_type = output.socket_type
                    
                    if output.switch_state:
                        # Alpha 开：添加混合节点
                        if socket_type == 'SHADER':
                            # Shader 类型使用专门的混合着色器
                            mix_node = node_tree.nodes.new('ShaderNodeMixShader')
                            mix_node.location = (group_output.location.x - 200, group_output.location.y - output.output_index * 100)
                            links.new(off_socket, mix_node.inputs[1])
                            links.new(on_socket, mix_node.inputs[2])
                            mix_node.inputs[0].default_value = output.mix_factor
                            links.new(mix_node.outputs[0], output_socket)
                        else:
                            # 其他类型使用通用混合节点
                            mix_node = node_tree.nodes.new('ShaderNodeMix')
                            mix_node.location = (group_output.location.x - 200, group_output.location.y - output.output_index * 100)
                            
                            # 先设置数据类型
                            if socket_type in ('FLOAT', 'VALUE'):
                                mix_node.data_type = 'FLOAT'
                            elif socket_type in ('COLOR', 'RGBA'):
                                mix_node.data_type = 'RGBA'
                            elif socket_type == 'VECTOR':
                                mix_node.data_type = 'VECTOR'
                            
                            # 使用接口名称连接（Blender 会自动映射到正确的索引）
                            links.new(off_socket, mix_node.inputs['A'])
                            links.new(on_socket, mix_node.inputs['B'])
                            mix_node.inputs['Factor'].default_value = output.mix_factor
                            links.new(mix_node.outputs['Result'], output_socket)
                    else:
                        # Alpha 关：直接连接 On 或 Off
                        target_socket = on_socket if output.use_on else off_socket
                        links.new(target_socket, output_socket)
                else:
                    # 非开关类型：设置默认值
                    if output.socket_type in ('FLOAT', 'VALUE'):
                        output_socket.default_value = output["float_value"] if "float_value" in output else 0.0
                    elif output.socket_type in ('COLOR', 'RGBA'):
                        output_socket.default_value = output.color_value
                    elif output.socket_type == 'VECTOR':
                        output_socket.default_value = output.vector_value

        self.report({'INFO'}, "Material panel settings applied")
        return {'FINISHED'}

    def apply_float_ui_range(self, output):
        '''把接口自定义范围写入 float_value（动态 IDProperty）的 UI 数据。

        只写 soft_min/soft_max 而不写 min/max（硬范围）：
        - 滑块拖动按 soft 范围限制（与原节点组拖动条行为一致）；
        - 点击输入框不受钳制，可输入任意值（与原节点组输入行为一致）。
        接口无范围时不写入，保持无限制数字框。
        '''
        if not output.has_float_range:
            return
        try:
            if "float_value" not in output:
                output["float_value"] = 0.0
            output.id_properties_ui("float_value").update(
                soft_min=output.float_min,
                soft_max=output.float_max,
                step=3,
                precision=3,
            )
        except Exception:
            pass


class VIEW3D_OT_CrafterPanelPrev(bpy.types.Operator):
    bl_idname = "crafter.panel_prev"
    bl_label = "Previous Panel"
    bl_description = " "
    
    def execute(self, context):
        scene = context.scene
        total = len(scene.Crafter_panels)
        if total > 0:
            if scene.Crafter_panels_index > 0:
                scene.Crafter_panels_index -= 1
            else:
                scene.Crafter_panels_index = total - 1  # 循环到最后一页
        return {'FINISHED'}


class VIEW3D_OT_CrafterPanelNext(bpy.types.Operator):
    bl_idname = "crafter.panel_next"
    bl_label = "Next Panel"
    bl_description = " "
    
    def execute(self, context):
        scene = context.scene
        total = len(scene.Crafter_panels)
        if total > 0:
            if scene.Crafter_panels_index < total - 1:
                scene.Crafter_panels_index += 1
            else:
                scene.Crafter_panels_index = 0  # 循环到第一页
        return {'FINISHED'}


class VIEW3D_OT_CrafterMaterialShaderPanel(bpy.types.Operator):
    bl_label = "Material Shader Panel"
    bl_idname = "crafter.material_shader_panel"
    bl_description = "Show Material Shader Panel"

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return name_material_settings in bpy.data.objects or can_reuse_material_setup(context)[0]

    def execute(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences

        obj = material_settings_object_for_panel(context)
        if obj is None:
            return {'FINISHED'}


        make_true_object_mode(context)

        obj.hide_select = False
        obj.hide_viewport = False
        context.view_layer.objects.active = obj

        bpy.ops.wm.window_new()
        window = bpy.context.window_manager.windows[-1]
        area = window.screen.areas[0]
        area.ui_type = 'ShaderNodeTree'
        
        for mat in obj.data.materials:
            if mat.use_nodes == True:
                nodes = mat.node_tree.nodes
                for node in nodes:
                    if node.type == "FRAME":
                        frame_node = node
                        nodes.active = node
                    
        obj.hide_viewport = True

        return {'FINISHED'}


# ==================== 打开材质列表文件夹 ====================

class VIEW3D_OT_CrafterOpenMaterials(bpy.types.Operator):
    bl_label = "Open Materials"
    bl_idname = "crafter.open_materials"
    bl_description = " "
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):
        folder_path = dir_materials
        open_folder(folder_path)

        return {'FINISHED'}

# ==================== 打开分类依据文件夹 ====================

class VIEW3D_OT_CrafterOpenClassificationBasis(bpy.types.Operator):
    bl_label = "Open Classification Basis"
    bl_idname = "crafter.open_classification_basis"
    bl_description = " "
    bl_options = {'REGISTER'}
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):
        folder_path = dir_classification_basis
        open_folder(folder_path)

        return {'FINISHED'}

# ==================== 应用解析法向强度 ====================

class VIEW3D_OT_CrafterSetParsedNormalStrength(bpy.types.Operator):
    bl_label = "Set Parsed Normal Strength"
    bl_idname = "crafter.set_parsed_normal_strength"
    bl_description = " "
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True
    
    def execute(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences

        if "C-Parsed_Normal_Strength" in bpy.data.node_groups:
            node_group_C_Parsed_Normal_Strength = bpy.data.node_groups["C-Parsed_Normal_Strength"]
            for node in node_group_C_Parsed_Normal_Strength.nodes:
                if node.type == "GROUP_OUTPUT":
                    node_output = node
                    break
            node_output.inputs[0].default_value = addon_prefs.Parsed_Normal_Strength

        return {'FINISHED'}

# ==================== 时间驱动（Time Driver，旧名 Crafter-time）====================
# 时间写在物体颜色属性的 alpha 通道上（驱动器 frame * fps_base / fps = 当前秒数），
# 材质里用 Object Info 节点的 Alpha 输出读取。一次驱动器求值，与几何量无关，可以常开。
# 内部 id 保持 add_craftertime/remove_craftertime，避免破坏已有的快捷键与脚本。

class VIEW3D_OT_CrafterAddCrafterTime(bpy.types.Operator):
    bl_label = "Add Time Driver"
    bl_idname = "crafter.add_craftertime"
    bl_description = "Write the current second (frame * fps_base / fps) into the object's color alpha with a driver. Material nodes read it from the Object Info node's Alpha output. The cost is one driver evaluation per object and no geometry work, so it can stay on while you work"
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        selected = False
        for obj in context.selected_objects:
            if obj.type == 'MESH':
                selected = True
                break
        mode_object = context.mode == 'OBJECT'
        return selected and mode_object
    def execute(self, context: bpy.types.Context):
        for object in context.selected_objects:
            if object.type == 'MESH':
                add_Crafter_time(object)

        return {'FINISHED'}

class VIEW3D_OT_CrafterRemoveCrafterTime(bpy.types.Operator):
    bl_label = "Remove Time Driver"
    bl_idname = "crafter.remove_craftertime"
    bl_description = "Remove the time driver from the object color alpha and set the alpha back to 1. The Crafter-time geometry node modifier left by older versions is cleaned up as well"
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True
    def execute(self, context: bpy.types.Context):
        for object in bpy.data.objects:
            remove_Crafter_time(object)
        return {'FINISHED'}

class VIEW3D_OT_CrafterTimeSettings(bpy.types.Operator):
    '''时间驱动的设置弹窗（和坐标选择器的齿轮一样，细项不占主面板）'''
    bl_label = "Time Driver Settings"
    bl_idname = "crafter.time_settings"
    bl_description = "Settings for the time driver: add it on import, and keep it refreshing while Cycles is the render engine"

    def draw(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences
        layout = self.layout
        layout.prop(addon_prefs, "Add_Crafter_time_On_Import")
        if hasattr(addon_prefs, "Cycles_Time_Refresh"):
            layout.prop(addon_prefs, "Cycles_Time_Refresh")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        return {'FINISHED'}

# ==================== 刷新 ====================

class VIEW3D_OT_CrafterReloadMaterials(bpy.types.Operator):#刷新材质列表
    bl_label = "Reload Materials"
    bl_idname = "crafter.reload_materials"
    bl_description = " "
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences

        addon_prefs.Materials_List.clear()
        for folder in os.listdir(dir_materials):
            base, extension = os.path.splitext(folder)
            if extension == ".blend":
                material_name = addon_prefs.Materials_List.add()
                material_name.name = base
        if (addon_prefs.Materials_List_index < 0 or addon_prefs.Materials_List_index >= len(addon_prefs.Materials_List)) and addon_prefs.Materials_List_index != 0:
            addon_prefs.Materials_List_index = 0
            
        return {'FINISHED'}

class VIEW3D_OT_CrafterReloadClassificationBasis(bpy.types.Operator):#刷新分类依据菜单
    bl_label = "Reload Classification Basis"
    bl_idname = "crafter.reload_classification_basis"
    bl_description = " "
    bl_options = {'REGISTER'}
    
    @classmethod
    def poll(cls, context: bpy.types.Context):
        return True

    def execute(self, context: bpy.types.Context):
        addon_prefs = context.preferences.addons[__addon_name__].preferences

        addon_prefs.Classification_Basis_List.clear()
        for folder in os.listdir(dir_classification_basis):
            if os.path.isdir(os.path.join(dir_classification_basis, folder)):
                plan_name = addon_prefs.Classification_Basis_List.add()
                plan_name.name = folder
        if (addon_prefs.Classification_Basis_List_index < 0 or addon_prefs.Classification_Basis_List_index >= len(addon_prefs.Classification_Basis_List)) and addon_prefs.Classification_Basis_List_index != 0:
            addon_prefs.Classification_Basis_List_index = 0

        return {'FINISHED'}

# ==================== UIList ====================

class VIEW3D_UL_CrafterMaterials(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        if self.layout_type in {"DEFAULT","COMPACT"}:
            layout.label(text=item.name)

class VIEW3D_UL_CrafterClassificationBasis(bpy.types.UIList):
     def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        if self.layout_type in {"DEFAULT","COMPACT"}:
            layout.label(text=item.name)

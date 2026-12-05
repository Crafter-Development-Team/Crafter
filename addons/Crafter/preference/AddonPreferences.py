import os
import sys

import bpy
from bpy.props import *
from bpy.types import AddonPreferences
from ..config import __addon_name__
from ..properties import *
from ..operators.Defs import dir_root_2_dir_versions, get_dir_save


class CrafterAddonPreferences(AddonPreferences):
    # this must match the add-on name (the folder name of the unzipped file)
    bl_idname = __addon_name__

    # https://docs.blender.org/api/current/bpy.props.html
    # The name can't be dynamically translated during blender programming running as they are defined
    # when the class is registered, i.e. we need to restart blender for the property name to be correctly translated.

# ========== 导入世界属性 ==========
    # NONE + browse operator: accept world folders and ReplayMod .mcpr files.
    # DIR_PATH alone cannot pick .mcpr (folder-only browser).
    World_Path: StringProperty(name="World path",
                               default="World path",
                               subtype="NONE",
                               update=lambda self, context: self.update_world_path(context)) # type: ignore
    XYZ_1: IntVectorProperty(name="XYZ-1",
                             default=(0,319,0),
                             description="Starting coordinates",
                             update=lambda self, context: context.area.tag_redraw() if context.area else None)# type: ignore
    XYZ_2: IntVectorProperty(name="XYZ-2",
                             default=(0,-64,0),
                             description="Ending coordinates",
                             update=lambda self, context: context.area.tag_redraw() if context.area else None)# type: ignore
    Dimensions_List: CollectionProperty(name="Dimensions List",
                                                    type=HistoryWorldVersion)#type: ignore
    Dimensions_List_index: IntProperty(name="Dimensions",
                                                   default=0)# type: ignore
    Advanced_Switch_Mode: BoolProperty(name="Advanced Switch Mode",
                                       description="Enable mix factor to blend On and Off",
                                       default=False,)# type: ignore
    Latest_World_List: CollectionProperty(name="Latest Worlds List",
                                            type=LatestWorld)#type: ignore
    Latest_World_List_index: IntProperty(name="Latest Worlds",
                                           default=0,
                                           update=lambda self, context: self.update_latest_world(context))# type: ignore
    History_World_Roots_List: CollectionProperty(name="History Worlds Roots List",
                                            type=HistoryWorldRoot)#type: ignore
    History_World_Roots_List_index: IntProperty(name="History World Roots",
                                           default=0,
                                           update=lambda self, context: self.reload_history_worlds_list(context))# type: ignore
    History_World_Versions_List: CollectionProperty(name="History Versions List",
                                                    type=HistoryWorldVersion)#type: ignore
    History_World_Versions_List_index: IntProperty(name="History Versions",
                                                   default=0,
                                                   update=lambda self, context: self.reload_history_worlds_list(context))# type: ignore
    History_World_Saves_List: CollectionProperty(name="History Saves List",
                                                 type=HistoryWorldSave)#type: ignore
    History_World_Saves_List_index: IntProperty(name="History Saves",
                                                default=0,
                                                update=lambda self, context: self.update_history_save(context))# type: ignore
    History_World_Settings_List: CollectionProperty(name="History Settings List",
                                                    type=HistoryWorldSetting)#type: ignore
    History_World_Settings_List_index: IntProperty(name="History Settings",
                                                   default=0,
                                                   update=lambda self, context: self.update_history_setting(context))# type: ignore
    Undivided_Vsersions_List: CollectionProperty(name="Undivided Versions List",
                                                type=UndividedVersion)#type: ignore
    Undivided_Vsersions_List_index: IntProperty(name="Undivided Versions",
                                                default=0)# type: ignore
    is_Undivided: BoolProperty(name="Undivided",
                               default=False,)# type: ignore
    Game_Resources_List: CollectionProperty(name="Resources",
                                            type=Resource)# type: ignore
    Game_Resources_List_index: IntProperty(name="Resource",
                                      default=0,)# type: ignore
    Game_unuse_Resources_List: CollectionProperty(name="Resources",
                                                  type=Resource)# type: ignore
    Game_unuse_Resources_List_index: IntProperty(name="Resource",
                                      default=0,)# type: ignore
    useChunkPrecision: BoolProperty(name="Chunk Precision",
                                    default=False,)# type: ignore
    keepBoundary: BoolProperty(name="Keep Boundary",
                               default=False,)# type: ignore
    strictDeduplication: BoolProperty(name="Strict Surface Pruning",
                                      default=True,)# type: ignore
    cullCave: BoolProperty(name="Cull Cave",
                           default=False,)# type: ignore
    exportLightBlock: BoolProperty(name="Export Light Block",
                                   default=False,)# type: ignore
    exportLightBlockOnly: BoolProperty(name="Only Export Light Block",
                                       default=False,)# type: ignore
    lightBlockSize: FloatProperty(name="Light Block Size",
                                   default=0.05,
                                   min=0.0001,
                                   max=1.0)# type: ignore
    allowDoubleFace: BoolProperty(name="Allow Double Face",
                                  default=False,)# type: ignore
    doubleSidedBackfaceCull: BoolProperty(name="Double-Sided Backface Cull",
                                          description="On material load, look up doubleSided.json (written by the exporter) and enable backface culling for the materials that use double-sided geometry: EEVEE render + shadow culling, and set the CI node's Cycles backface-cull input to 1. Solid geometry of other materials keeps rendering both sides, so no light leaks",
                                          default=True,)# type: ignore
    mergeSameDoubleSided: BoolProperty(name="Merge Lossless Double-Sided",
                                       description="Merge a double-sided pair into one face only when both faces have one-to-one aligned UVs in 3D space (both sides show the exact same unflipped image as keeping two faces). Geometry like crops, vines and lily pads usually keeps both faces to support SSS and backface culling, so this is off by default",
                                       default=False,)# type: ignore
    mergeMirrorDoubleSided: BoolProperty(name="Merge Flipped Double-Sided",
                                         description="Merge double-sided pairs that share the same texture and UV region whose back side flips when merged into a single face (the common setup for vanilla flowers, grass and bushy leaves; lossless aligned pairs are controlled by Merge Lossless Double-Sided). Off by default to keep both faces for SSS and backface culling; turn it on to halve foliage face counts (merged materials skip backface culling so the single face stays visible from both sides)",
                                         default=False,)# type: ignore
    plantOffset: BoolProperty(name="Plant Offset",
                              description="Apply the vanilla random offset (BlockBehaviour.OffsetType) to plants and flowers: grass, ferns and flowers shift up to 0.25 blocks horizontally, grass-type plants also sink up to 0.2 blocks. The shift comes from the block position exactly like in game, so every export of the same world matches. Turn it off to keep every plant centred in its block",
                              default=True)# type: ignore
    doubleSidedFaceOffset: FloatProperty(name="Double-Sided Offset",
                                         description="Outward offset of the reverse face of a zero-thickness plane, in metres (1 block = 1 m); keeps the two coincident faces from z-fighting when backface culling is off. It must stay above the float precision at your coordinates: 0.0001 is only safe within roughly 1000 blocks of the origin, 0.0005 within about 4000, 0.003 anywhere. 0 keeps the faces exactly coincident",
                                         default=0.0005,
                                         min=0.0,
                                         max=0.05,
                                         precision=4,
                                         step=0.01)# type: ignore
    overlayLayerStep: FloatProperty(name="Coincident Offset",
                                    description="Outward offset in metres (1 block = 1 m) for coincident faces: per-layer offset for overlay faces (grass side / CTM overlay), and the outward push that separates a zero-thickness decal's edge face from the neighbouring block's contact face (thin decals like Cluttered mod polaroids z-fight otherwise). Keep it above the float precision at your coordinates: 0.0001 is only safe within roughly 1000 blocks of the origin, 0.0005 within about 4000, 0.001+ anywhere. Increase it if z-fighting persists in EEVEE",
                                    default=0.0005,
                                    min=0.0002,
                                    max=0.05,
                                    precision=4)# type: ignore
    # 导入对话框的可折叠分区状态；只影响布局，不影响导出
    Show_Surface_Section: BoolProperty(name="Surface Section", default=True)# type: ignore
    Show_Material_Section: BoolProperty(name="Material Section", default=False)# type: ignore
    Show_Output_Section: BoolProperty(name="Output Section", default=False)# type: ignore
    Show_Layout_Section: BoolProperty(name="Layout Section", default=False)# type: ignore
    Show_Split_Section: BoolProperty(name="Split Section", default=False)# type: ignore
    Show_Values_Section: BoolProperty(name="Values Section", default=False)# type: ignore
    Show_Chunk_Section: BoolProperty(name="Chunk Section", default=False)# type: ignore
    Show_LOD_Section: BoolProperty(name="LOD Section", default=False)# type: ignore
    Show_Resources_Section: BoolProperty(name="Resources Section", default=True)# type: ignore
    mergeModTextures: BoolProperty(name="Merge Mod Textures",
                                   description="Let mod blocks reuse the material already created for the same texture instead of creating one material per block (vanilla blocks are never merged with each other). Materials with tint or overlay are excluded. This greatly reduces the material count and speeds up material processing; turn it off to get one material per block again",
                                   default=True)# type: ignore
    useEntityModels: BoolProperty(name="Entities",
                                  description="Include the mobs and entities found inside the selected area. They come in with their own models, textures, tint and overlay metadata",
                                  default=True,)# type: ignore
    splitImportByMaterial: BoolProperty(name="Split by Material",
                                        description="Write one OBJ object per material, so the importer creates a separate Blender object for each material. This can produce a very large number of objects on big imports and slows down import and editing",
                                        default=False,)# type: ignore
    splitImportByBlock: BoolProperty(name="Split by Block",
                                     description="Write one OBJ object per block ID, so the importer creates a separate Blender object for each block type (a block keeps all of its materials in one object). Merge Mod Textures is disabled for this import so every block gets its own material. This can produce a very large number of objects",
                                     default=False,)# type: ignore
    World_Layout: BoolProperty(name="World Layout",
                               description="Lay out imported worlds instead of leaving them at Minecraft absolute coordinates. The first import is centred on the world origin (X/Z) with its lowest point on the ground; later imports are placed side by side in a shelf grid. Toggling this only affects future imports",
                               default=True,)# type: ignore
    World_Layout_Distribute_Later: BoolProperty(name="Distribute Later Imports",
                                                description="When World Layout is on, place later imports in the next free shelf slot based on their world path. Turn this off to keep later imports at their Minecraft absolute coordinates",
                                                default=True,)# type: ignore
    notexportFullModel: BoolProperty(name="As Chunk",
                                  default=False,)# type: ignore
    autoPartitionSettings: BoolProperty(name="Auto Chunk Settings",
                                        description="Automatically calculate chunk size and batch memory from the selected area and available RAM",
                                        default=True,)# type: ignore
    forceFullModel: BoolProperty(name="Force full model",
                                 default=True,)# type: ignore
    partitionSize: IntProperty(name="Chunk Side Length",
                               description="Side length in chunks; for example, 3 means each OBJ contains up to 3x3 = 9 chunks",
                               default=4,
                               min=1)#type: ignore
    maxTasksPerBatch: IntProperty(name="Max Tasks per Batch",
                                  default=2048,
                                  min=1)# type: ignore
    Max_LOD_Level: EnumProperty(name="Max LOD Level",
                               default="0",
                               items=[("0","Off","0"),
                                      ("1","1","1"),
                                      ("2","2","2"),
                                      ("3","3","3"),
                                      ("4","4","4"),])#type: ignore
    no_lod_blocks: BoolProperty(name="List of Blocks not LOD",
                            default=False,)# type: ignore
    useBiomeColors: BoolProperty(name="Biome Colors",
                                  default=True,)# type: ignore
    useUnderwaterLOD: BoolProperty(name="Underwater LOD",
                                   default=False,)# type: ignore
    useGreedyMesh: BoolProperty(name="Greedy Mesh",
                                default=True,)# type: ignore
    variantSeedMode: EnumProperty(name="Variant Seed Mode",
                                  description="How weighted block model variants are picked",
                                  items=[("game","Same as Game","Pick by block position seed exactly like Minecraft (reproducible across imports)"),
                                         ("first","First Variant","Always use the first variant of every block"),
                                         ("random","Random","Pick a random variant on every import (not reproducible)")],
                                  default="game",)#type: ignore
    isLODAutoCenter: BoolProperty(name="LOD Auto Center",
                                  default=True,)# type: ignore
    LODCenterX: IntProperty(name="LOD Center X",
                            default=0)# type: ignore
    LODCenterZ: IntProperty(name="LOD Center Z",
                            default=0)# type: ignore
    LOD0renderDistance: IntProperty(name="No LOD Distance",
                                   default=8,
                                   min=0)# type: ignore
    LOD1renderDistance: IntProperty(name="LOD1 Distance",
                                   default=8,
                                   min=0)# type: ignore
    LOD2renderDistance: IntProperty(name="LOD2 Distance",
                                   default=8,
                                   min=0)# type: ignore
    LOD3renderDistance: IntProperty(name="LOD3 Distance",
                                   default=8,
                                   min=0)# type: ignore
    Game_Resources: BoolProperty(name="Game Resources",
                                  default=True,)# type: ignore
    Auto_Load_Material: BoolProperty(name="Load Material",
                                      default=True,)# type: ignore
    Custom_Path: BoolProperty(name="Custom Path",
                                  default=False,)# type: ignore
    is_Game_Path: BoolProperty(name="Game Path",
                                  default=False,)# type: ignore
    Custom_Jar_Path: StringProperty(name="Jar Path",
                                        subtype="FILE_PATH",
                                        default="Jar Path")# type: ignore
    Java_Path: StringProperty(name="Java Path",
                              subtype="FILE_PATH",
                              default="")# type: ignore
    use_Custom_mods_Path: BoolProperty(name="Custom Mods",
                                        default=False,)# type: ignore
    Custom_mods_Path: StringProperty(name="Mods Path",
                                        subtype="DIR_PATH",
                                        default="Mods Path")# type: ignore
# ========== 替换资源包属性 ==========
    Resources_Plans_List: CollectionProperty(name="Resources Plans",type=ResourcePlan)#type: ignore
    Resources_Plans_List_index: IntProperty(name="Resources",
                                            default=0,
                                            update=lambda self, context: self.reload_resources(context))# type: ignore
    Resources_List: CollectionProperty(name="Resources",type=ResourcePlansInfo)# type: ignore
    Resources_List_index: IntProperty(name="Resource",
                                      default=0)# type: ignore
    Texture_Interpolation: EnumProperty(name="Texture Interpolation",
                                        items=[("Linear","Linear","Linear interpolation"),
                                               ("Closest","Closest","No interpolation (sample closest texel)"),
                                               ("Cubic","Cubic","Cubic interpolation"),
                                               ("Smart","Smart","Bicubic when magnifying, else bilinear (OSL only)")],
                                        default="Closest",
                                        description="Texture interpolation method",
                                        update=lambda self, context: self.update_texture_interpolation(context))# type: ignore
# ========== 加载材质属性 ==========
    PBR_Parser: EnumProperty(name="PBR Parser",
                              items=[("lab_PBR_1.3","lab PBR 1.3","1-R,G as F0,Emission in Alpha"),
                                     ("old_PBR","old PBR","1-R,G as Metallic,Emission in B")],
                              default="lab_PBR_1.3",
                              description="How to parse PBR texture(and normal texture)",
                              update=lambda self, context: self.update_PBR_Parser(context))# type: ignore
    Parsed_Normal_Strength: FloatProperty(name="Parsed Normal Strength",
                                          default=1.0,
                                          min=0.0,
                                          max=100.0,
                                          description=" ",
                                          update=lambda self,context: self.set_parsed_normal_strength(context))# type: ignore
    Add_Crafter_time_On_Import: BoolProperty(name="Add Time Driver on Import",
                                             description="Automatically give imported objects a time driver: the object color alpha holds the current second (frame * fps_base / fps), and material nodes read it from the Object Info node's Alpha output. No geometry nodes are involved, so it costs nothing on heavy geometry",
                                             default=True)# type: ignore
    Cycles_Time_Refresh: BoolProperty(name="Refresh Time in Cycles",
                                      description="Cycles only re-reads an object's color when it is told that object changed, so a driven time value freezes until the render engine is switched. With this on, the objects that carry a time driver are marked on every frame change while Cycles is the render engine, which makes the time advance during playback and in the Rendered viewport. Marking is skipped while a final render is running (Cycles re-evaluates the scene every frame there, and touching the depsgraph from the render thread can corrupt it) and re-applied when the render ends; EEVEE is never touched",
                                      default=True)# type: ignore
    # Crafter-time 换实现的迁移标记：不等于 CRAFTER_TIME_PREFS_VERSION 就说明还没迁移过
    Crafter_time_prefs_version: IntProperty(name="Crafter Time Prefs Version",
                                            default=0,
                                            options={'HIDDEN'})# type: ignore
    # 合并镜像双面改为默认开启的迁移标记
    merge_mirror_prefs_version: IntProperty(name="Merge Mirror Prefs Version",
                                            default=0,
                                            options={'HIDDEN'})# type: ignore
    Search_PBR_On_Load: BoolProperty(name="Search PBR",
                                     description="When loading or reloading materials from the panel button, look for PBR/normal textures next to the base color texture. Textures the material already has are kept as is, only the missing one is searched for. Loading during import is not affected",
                                     default=True)# type: ignore
    Materials_List: CollectionProperty(name="Materials",type=Material)#type: ignore
    Materials_List_index: IntProperty(name="Material",default=0)# type: ignore
    Classification_Basis_List: CollectionProperty(name="Classification Basis",type=ClassificationBasisl)# type: ignore
    Classification_Basis_List_index: IntProperty(name="Classification Basis",default=0)# type: ignore
    Default_Metallic: FloatProperty(name="Metallic",
                                    subtype="FACTOR",
                                    default=0.0,
                                    min=0.0,
                                    max=1.0,)# type: ignore
    Default_Roughness: FloatProperty(name="Roughness",
                                    subtype="FACTOR",
                                    default=0.75,
                                    min=0.0,
                                    max=1.0,)# type: ignore
    Default_IOR: FloatProperty(name="IOR",
                                subtype="FACTOR",
                                default=1.5,
                                min=1.0,
                                max=10.0,)# type: ignore
    Default_Emission_Strength: FloatProperty(name="Emission Strength",
                                          subtype="FACTOR",
                                          default=0.0,
                                          min=0.0,
                                          max=1.0,)# type: ignore
    # 性能开关：默认关闭，只在确实需要时才建群系纹理/解析器；
    # 打开后恢复旧行为（不管需不需要都加），用于排查兼容问题。
    Always_Add_Biome_Tex: BoolProperty(name="Always Add Biome Texture",
                                       description="Add the biome color texture node to every material, even ones that do not use biome colors (slower import and bigger shaders)",
                                       default=False)# type: ignore
    Always_Add_PBR_Parser: BoolProperty(name="Always Add PBR Parser",
                                        description="Add the PBR parser to every material, even ones without PBR or normal textures (bigger shaders)",
                                        default=False)# type: ignore
    Parallax_Iterations: IntProperty(name="Parallax Iterations",
                                     min=8,
                                     default=30)# type: ignore
    Parallax_Smooth: BoolProperty(name="Parallax Smooth",
                                  default=False)# type: ignore
    Parallax_Depth: FloatProperty(name="Parallax Depth",
                                  default=0.25,
                                  min=0.001,
                                  max=2.0,
                                  update=lambda self, context: self.set_parallax_depth(context))# type: ignore
    Parallax_Guess_Height: BoolProperty(name="Guess Height",
                                        description="Use base color as height",
                                        default=False)# type: ignore
    Parallax_Guess_Height_Scale: FloatProperty(name="Scale of Guess Height",
                                             default=0.5,
                                             max=1,
                                             min=0)# type: ignore
    Parallax_Use_POM_Interpolation: BoolProperty(name="POM Interpolation",
                                                 description="POM interpolation is often underwhelming on Minecraft-style textures; binary refinement is disabled while this is on",
                                                 default=False)# type: ignore
    Parallax_Refine_Steps: IntProperty(name="Binary Steps",
                                       description="Binary refinement iterations after step sampling; 0 = pure step sampling",
                                       default=3,
                                       min=0,
                                       max=16)# type: ignore
    # Blender 5.0+ 才用 Repeat Zone；旧版本不显示也不使用
    Parallax_Use_Repeat_Zone: BoolProperty(name="Use Repeat Zone",
                                           description="Blender 5.0+ only: build the parallax iteration with a shader Repeat Zone. Older Blender versions ignore this switch",
                                           default=True)# type: ignore
    # Repeat Zone 默认改为开启的迁移标记
    parallax_repeat_prefs_version: IntProperty(name="Parallax Repeat Prefs Version",
                                               default=0,
                                               options={'HIDDEN'})# type: ignore
    
# ========== 其他功能属性 ==========
    Other_index: IntProperty(name="Other Function's Index",
                                      default=0)# type: ignore
    
    # ========== 其他功能属性 ==========
    Asset_Path: StringProperty(name="Asset Path",
                               subtype="FILE_PATH",
                               default="Asset Path")# type: ignore
# ========== 偏好设置面板 ==========
    def draw(self, context: bpy.types.Context):
        layout = self.layout
        col_default_PBR  = layout.column()
        col_default_PBR.prop(self, "Default_Metallic")
        col_default_PBR.prop(self, "Default_Roughness")
        col_default_PBR.prop(self, "Default_IOR")
        col_default_PBR.prop(self, "Default_Emission_Strength")
        col_default_PBR.prop(self, "Always_Add_Biome_Tex")
        col_default_PBR.prop(self, "Always_Add_PBR_Parser")
# ==========修改变量操作==========
    def update_world_path(self, context):
        if context.area:
            context.area.tag_redraw()
        bpy.ops.crafter.reload_all()
        return None

    def reload_all(self, context):
        bpy.ops.crafter.reload_all()
        return None
    
    def update_texture_interpolation(self, context):
        bpy.ops.crafter.set_texture_interpolation()
        return None
    
    def update_PBR_Parser(self, context):
        bpy.ops.crafter.set_pbr_parser()
        return None
    def reload_latest_worlds_list(self, context):
        bpy.ops.crafter.reload_latest_worlds_list()
        return None

    def update_latest_world(self, context):
        """选中最近世界时自动应用路径"""
        self.reload_latest_worlds_list(context)
        if self.Latest_World_List_index >= 0 and self.Latest_World_List_index < len(self.Latest_World_List):
            world_info = self.Latest_World_List[self.Latest_World_List_index].name.split("|")
            if len(world_info) == 3:
                save_name, version, dot_minecraft = world_info
                # 尝试构建存档路径
                if self.is_Undivided:
                    dir_save = os.path.join(dot_minecraft, "saves", save_name)
                else:
                    dir_versions = dir_root_2_dir_versions(dot_minecraft)
                    dir_save = os.path.join(dir_versions, version, "saves", save_name)
                if os.path.exists(dir_save):
                    self.World_Path = dir_save

    def update_history_save(self, context):
        """选中历史存档时自动应用路径"""
        self.reload_history_worlds_list(context)
        if (self.History_World_Saves_List_index >= 0 and
            self.History_World_Saves_List_index < len(self.History_World_Saves_List) and
            len(self.History_World_Roots_List) > 0):
            dir_save = get_dir_save(context)
            if os.path.exists(dir_save):
                self.World_Path = dir_save

    def update_history_setting(self, context):
        """选中历史坐标设置时自动应用"""
        if self.History_World_Settings_List_index >= 0 and self.History_World_Settings_List_index < len(self.History_World_Settings_List):
            settings_str = self.History_World_Settings_List[self.History_World_Settings_List_index].name
            parts = settings_str.split(" ")
            if len(parts) == 6:
                self.XYZ_1 = (int(parts[0]), int(parts[1]), int(parts[2]))
                self.XYZ_2 = (int(parts[3]), int(parts[4]), int(parts[5]))

    def reload_history_worlds_list(self, context):
        bpy.ops.crafter.reload_history_worlds_list()
        return None
    def set_parsed_normal_strength(self, context):
        bpy.ops.crafter.set_parsed_normal_strength()
        return None
    def reload_resources(self, context):
        bpy.ops.crafter.reload_all()
        bpy.ops.crafter.reload_resources()
        return None
    def set_parallax_depth(self, context):
        bpy.ops.crafter.set_parallax_depth()
        return None


# Crafter-time 从几何节点换成颜色 alpha 驱动器后，这项开关已经没有性能代价了。
# 老配置里存着的 False 是"几何节点会掉帧"时代的取舍，这里一次性翻成开；
# 之后用户想关还是可以自己关（版本号记在偏好里，只迁移一次）。
CRAFTER_TIME_PREFS_VERSION = 1


def migrate_crafter_time_preference():
    '''老偏好里关着的"导入时添加Crafter-time"一次性打开（换了实现，默认开启）'''
    try:
        addon_prefs = bpy.context.preferences.addons[__addon_name__].preferences
        if addon_prefs is None:
            return
        if addon_prefs.Crafter_time_prefs_version >= CRAFTER_TIME_PREFS_VERSION:
            return
        addon_prefs.Add_Crafter_time_On_Import = True
        addon_prefs.Crafter_time_prefs_version = CRAFTER_TIME_PREFS_VERSION
    except (KeyError, AttributeError):
        # 注册早期偏好实例可能还取不到，或者属性还没注册：跳过一次，下次启动再迁移
        return


# 两个双面合并开关现在默认都关（保留正反双面以支持 SSS 与背面剔除）；
# v2 把此前 v1 自动迁成开启的旧偏好一次性重置回关闭，之后用户仍可手动勾上并持久化。
MERGE_MIRROR_PREFS_VERSION = 2


def migrate_merge_mirror_preference():
    '''老偏好一次性重置为两个双面合并均默认关闭'''
    try:
        addon_prefs = bpy.context.preferences.addons[__addon_name__].preferences
        if addon_prefs is None:
            return
        if getattr(addon_prefs, "merge_mirror_prefs_version", 0) >= MERGE_MIRROR_PREFS_VERSION:
            return
        addon_prefs.mergeSameDoubleSided = False
        addon_prefs.mergeMirrorDoubleSided = False
        addon_prefs.merge_mirror_prefs_version = MERGE_MIRROR_PREFS_VERSION
    except (KeyError, AttributeError):
        return


# Repeat Zone 视差现在默认开；老实验版本里存着的 False 一次性迁成开，之后用户仍可手动关。
PARALLAX_REPEAT_PREFS_VERSION = 1


def migrate_parallax_repeat_preference():
    '''老偏好里"Repeat Zone 视差"默认关的一次性打开（仅 5.0+ 真正生效）'''
    try:
        addon_prefs = bpy.context.preferences.addons[__addon_name__].preferences
        if addon_prefs is None:
            return
        if getattr(addon_prefs, "parallax_repeat_prefs_version", 0) >= PARALLAX_REPEAT_PREFS_VERSION:
            return
        addon_prefs.Parallax_Use_Repeat_Zone = True
        addon_prefs.parallax_repeat_prefs_version = PARALLAX_REPEAT_PREFS_VERSION
    except (KeyError, AttributeError):
        return

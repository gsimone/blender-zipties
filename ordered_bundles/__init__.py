"""Ordered Bundles — native Blender node cable management."""

import bpy
from bpy.props import BoolProperty, FloatProperty, PointerProperty

from .bridge import adjust_elbows, bundle, clear, connections, layout, managed, replace
from .grips import CLIP, draw_grips
from .router import Options
from .tie import sweep, tie


class OB_Settings(bpy.types.PropertyGroup):
    strength: FloatProperty(
        name="Bundling",
        default=0.75,
        min=0,
        max=3,
        description="Cost of opening a fresh corridor relative to reusing one",
    )
    spacing: FloatProperty(
        name="Lane spacing",
        default=13,
        min=5,
        max=48,
        description="Desired center-to-center spacing in node units",
    )
    roundness: FloatProperty(
        name="Elbow Roundness",
        description="Soften automatic bends where space allows. Zero keeps square corners",
        default=0.5,
        min=0,
        max=1,
        subtype="FACTOR",
        precision=2,
    )
    minimum: FloatProperty(
        name="Minimum span",
        default=350,
        min=0,
        soft_max=1500,
        description="Keep shorter links direct, in node units",
    )
    beta: FloatProperty(
        name="β lens",
        default=0.5,
        min=0,
        max=1,
        description="Pull detours toward the endpoint lens. Lower is tighter; zero disables",
    )
    selected: BoolProperty(
        name="Between selected nodes",
        default=False,
        description="Auto-route only links with both endpoints selected",
    )


class Editor:
    @classmethod
    def poll(cls, context):
        space = context.space_data
        return (
            space
            and space.type == "NODE_EDITOR"
            and space.edit_tree
            and space.edit_tree.bl_idname in {"ShaderNodeTree", "GeometryNodeTree"}
            and space.edit_tree.is_editable
        )


class Route:
    magic = False

    def execute(self, context):
        s = context.window_manager.ordered_bundles
        try:
            stats = bundle(
                context.space_data.edit_tree,
                Options(s.strength, s.spacing, s.minimum, s.beta, s.roundness),
                self.magic or s.selected,
                zip_ties=self.magic,
            )
        except (ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if not stats["wires"]:
            self.report({"INFO"}, "No routable wires. Check selection, span and free space")
            return {"CANCELLED"}
        ties = f"{stats['ties']} ties · " if self.magic else ""
        self.report(
            {"INFO"},
            f"{ties}{stats['wires']} wires · {stats['peak']} lanes at peak · {stats['missed']} skipped",
        )
        return {"FINISHED"}


class OB_OT_magic(Route, Editor, bpy.types.Operator):
    bl_idname = "node.do_the_magic_for_me"
    bl_label = "Do the Magic for Me"
    bl_description = "Route wires between selected nodes and add zip ties to shared runs"
    bl_options = {"UNDO"}
    magic = True


class OB_OT_route(Route, Editor, bpy.types.Operator):
    bl_idname = "node.ordered_bundles"
    bl_label = "Route Ordered Bundles"
    bl_description = "Build parallel lanes around nodes or refresh existing routes"
    bl_options = {"UNDO"}


class OB_OT_elbows(Editor, bpy.types.Operator):
    bl_idname = "node.update_bundle_elbows"
    bl_label = "Update Bundle Elbows"
    bl_description = "Apply roundness to existing automatic routes without moving ties or rerouting"
    bl_options = {"UNDO"}

    def execute(self, context):
        s = context.window_manager.ordered_bundles
        count = adjust_elbows(
            context.space_data.edit_tree,
            Options(spacing=s.spacing, roundness=s.roundness),
            s.selected,
        )
        if not count:
            self.report({"INFO"}, "No automatic elbows to adjust at this setting")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Adjusted {count} elbows")
        return {"FINISHED"}


class OB_OT_clear(Editor, bpy.types.Operator):
    bl_idname = "node.clear_ordered_bundles"
    bl_label = "Clear Ordered Bundles"
    bl_description = "Reconnect intact generated chains directly"
    bl_options = {"UNDO"}
    selected: BoolProperty(default=False)

    def execute(self, context):
        n = clear(context.space_data.edit_tree, self.selected)
        self.report({"INFO"}, f"Restored {n} direct links")
        return {"FINISHED"} if n else {"CANCELLED"}


class OB_OT_select(Editor, bpy.types.Operator):
    bl_idname = "node.select_cable_tie"
    bl_label = "Select Cable Tie"
    bl_description = "Select reroutes made in the same operation as the active reroute"

    def execute(self, context):
        tree = context.space_data.edit_tree
        batch = tree.nodes.active and managed(tree.nodes.active)
        if not batch:
            self.report({"INFO"}, "Activate a generated reroute first")
            return {"CANCELLED"}
        grip = tree.nodes.active.get(CLIP) if batch.startswith("auto:") else None
        for n in tree.nodes:
            n.select = n.get(CLIP) == grip if grip else managed(n) == batch
        return {"FINISHED"}


class OB_OT_tie(Editor, bpy.types.Operator):
    bl_idname = "node.tie_cables"
    bl_label = "Sweep to Tie Cables"
    bl_description = "Drag a line through direct wires, release to tie, then G to move"
    bl_options = {"UNDO"}
    handle = None
    start = None

    def invoke(self, context, event):
        self.area = context.area
        self.region = next(r for r in self.area.regions if r.type == "WINDOW")
        self.tree = context.space_data.edit_tree
        self.links = [c for c in connections(self.tree) if not c.chain]
        self.boxes, self.wires = layout(self.tree, self.links)
        self.curving = context.preferences.themes[0].node_editor.noodle_curving
        self.scale = context.preferences.system.ui_scale or 1
        self.hits = {}
        self.area.header_text_set("Drag across direct wires to tie   •   Esc to cancel")
        context.window.cursor_modal_set("CROSSHAIR")
        self.handle = bpy.types.SpaceNodeEditor.draw_handler_add(
            self.draw_sweep, (), "WINDOW", "POST_PIXEL"
        )
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def draw_sweep(self):
        if bpy.context.area != self.area or self.start is None:
            return
        import blf
        import gpu
        from gpu_extras.batch import batch_for_shader

        color = (0.25, 1, 0.69, 1) if len(self.hits) >= 2 else (1, 0.65, 0.22, 1)
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        batch = batch_for_shader(shader, "LINES", {"pos": [(*self.start, 0), (*self.end, 0)]})
        shader.bind()
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 3.0)
        shader.uniform_float("color", color)
        batch.draw(shader)
        blf.position(0, self.end[0] + 12, self.end[1] + 12, 0)
        blf.size(0, 15 * self.scale)
        blf.color(0, *color)
        blf.draw(0, f"{len(self.hits)} wires")

    def cancel(self, context):
        if self.handle:
            bpy.types.SpaceNodeEditor.draw_handler_remove(self.handle, "WINDOW")
            self.handle = None
        context.window.cursor_modal_restore()
        self.area.header_text_set(None)
        self.area.tag_redraw()

    def modal(self, context, event):
        if event.type in {"RIGHTMOUSE", "ESC", "WINDOW_DEACTIVATE"}:
            self.cancel(context)
            return {"CANCELLED"}
        p = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            self.start = p
        if self.start is None:
            return {"RUNNING_MODAL"}
        self.end = p
        stroke = [
            tuple(c / self.scale for c in self.region.view2d.region_to_view(*v))
            for v in (self.start, self.end)
        ]
        self.hits = sweep(self.wires, stroke, self.curving)
        self.area.tag_redraw()
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self.cancel(context)
            spacing = context.window_manager.ordered_bundles.spacing
            routes = tie(self.wires, self.hits, spacing, self.boxes)
            if not routes:
                self.report({"INFO"}, "Sweep two or more forward wires in a clear gap")
                return {"CANCELLED"}
            replace(self.tree, [(self.links[i], pts) for i, pts in routes.items()], select=True)
            self.report({"INFO"}, f"Tied {len(routes)} wires. Press G to move")
            return {"FINISHED"}
        return {"RUNNING_MODAL"}


class OB_PT_panel(Editor, bpy.types.Panel):
    bl_label = "Ordered Bundles"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = "Cables"

    def draw(self, context):
        ui = self.layout
        s = context.window_manager.ordered_bundles
        ui.prop(s, "spacing")
        ui.operator("node.tie_cables", icon="CURVE_PATH")
        ui.operator("node.select_cable_tie")
        ui.separator()
        ui.prop(s, "roundness", slider=True)
        ui.operator("node.update_bundle_elbows", text="Update Elbows", icon="FILE_REFRESH")
        ui.operator("node.do_the_magic_for_me", icon="MODIFIER")
        ui.separator()
        ui.prop(s, "strength", slider=True)
        ui.prop(s, "beta", slider=True)
        ui.prop(s, "minimum")
        ui.prop(s, "selected")
        row = ui.row()
        row.scale_y = 1.4
        row.operator("node.ordered_bundles", text="Route Automatically", icon="NODETREE")
        row = ui.row(align=True)
        row.operator("node.clear_ordered_bundles", text="Clear Selected").selected = True
        row.operator("node.clear_ordered_bundles", text="Clear All").selected = False


def commands(self, context):
    if Editor.poll(context):
        self.layout.separator()
        self.layout.operator("node.tie_cables")
        self.layout.operator("node.do_the_magic_for_me")
        self.layout.operator("node.update_bundle_elbows")


classes = (
    OB_Settings,
    OB_OT_magic,
    OB_OT_route,
    OB_OT_elbows,
    OB_OT_clear,
    OB_OT_select,
    OB_OT_tie,
    OB_PT_panel,
)


def register():
    global handler
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.NODE_MT_node.append(commands)
    handler = bpy.types.SpaceNodeEditor.draw_handler_add(draw_grips, (), "WINDOW", "POST_PIXEL")
    bpy.types.WindowManager.ordered_bundles = PointerProperty(type=OB_Settings)


def unregister():
    bpy.types.SpaceNodeEditor.draw_handler_remove(handler, "WINDOW")
    bpy.types.NODE_MT_node.remove(commands)
    del bpy.types.WindowManager.ordered_bundles
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

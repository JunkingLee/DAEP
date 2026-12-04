from pathlib import Path


HTML = Path("web/index.html").read_text(encoding="utf-8")
MAIN = Path("app/main.py").read_text(encoding="utf-8")


def test_workflow_designer_supports_full_stage_lifecycle_and_sla():
    for marker in [
        "function openGateDesigner(",
        "function addWorkflowStage()",
        "function moveWorkflowStage(",
        "function removeWorkflowStage(",
        "function applyWorkflowStageEditor()",
        "function validateWorkflowDesigner()",
        "function saveWorkflowDesigner()",
        "wfEditSla",
        "data-wf-edge",
        "流程预览",
        "系统治理阶段不可删除",
    ]:
        assert marker in HTML, f"missing Workflow Designer capability: {marker}"


def test_workflow_runtime_only_offers_configured_next_stages():
    assert "currentWorkflowStage?.next_keys" in HTML
    assert "nextWorkflowStages.filter(s=>s.key!=='DONE')" in HTML
    assert "允许的下一步" in HTML
    assert "SLA " in HTML
    assert "t.status==='READY'?stages.find(s=>s.key==='OPEN'):null" in HTML


def test_project_gate_designer_exposes_policy_fields_and_locked_system_gates():
    for marker in [
        "function renderProjectGates()",
        "function openProjectGateDesigner(",
        "function saveProjectGate()",
        "required_roles",
        "required_evidence",
        "required_all_tasks_done",
        "applies_to",
        "系统强制",
        "系统强制 Gate 不允许修改",
    ]:
        assert marker in HTML, f"missing project Gate capability: {marker}"


def test_workflow_backend_keeps_project_scope_and_system_governance():
    for marker in [
        "@app.get('/api/v1/projects/{pid}/workflow')",
        "@app.put('/api/v1/projects/{pid}/workflow')",
        "@app.get('/api/v1/projects/{pid}/gates')",
        "@app.put('/api/v1/projects/{pid}/gates/{gate_key}')",
        "Project manager or platform administrator required",
        "System governance requires a REVIEW stage",
        "System governance gate cannot be disabled or weakened",
        "task.workflow.transitioned",
        "project.workflow.updated",
    ]:
        assert marker in MAIN, f"missing Workflow backend contract: {marker}"


def test_workflow_designer_is_responsive_and_does_not_offer_unsafe_disable_switch():
    assert ".wf-layout{display:grid" in HTML
    assert "@media(max-width:760px){.wf-layout" in HTML
    assert "Workflow 规则校验已启用" in HTML
    assert 'id="wfEnabled"' not in HTML


def test_builtin_workflow_template_catalog_and_safe_application():
    for template_id in [
        "software_delivery",
        "project_management",
        "approval",
        "bug_fix",
        "content_production",
        "agent_automation",
    ]:
        assert "id:'" + template_id + "'" in HTML
    for marker in [
        "function openWorkflowTemplatePicker()",
        "function previewWorkflowTemplate(",
        "function applyWorkflowTemplate(",
        "const incompatible=[...new Set(projectTasks",
        "请先迁移这些任务，再应用模板",
        "模板只载入当前编辑器草稿，仍需检查并显式保存",
        "openWorkflowTemplatePicker()",
    ]:
        assert marker in HTML, f"missing Workflow template capability: {marker}"
    assert "REVIEW" in HTML and "DONE" in HTML



def test_workflow_template_center_has_search_categories_and_responsive_catalog():
    for marker in [
        "workflowTemplateCategories()",
        "renderWorkflowTemplateCatalog()",
        "setWorkflowTemplateCategory(",
        "wfTemplateSearch",
        "wfTemplateFilters",
        "wf-template-grid",
        "查看详情",
        "使用模板",
        "workflow-template-modal",
        "@media(max-width:760px){#modal.workflow-template-modal",
    ]:
        assert marker in HTML, f"missing Workflow template center UX: {marker}"


def test_custom_workflow_template_catalog_is_connected_to_persistent_api():
    for marker in [
        "loadWorkflowCustomTemplates()",
        "workflowTemplateFromApi(",
        "workflowTemplateAll()",
        "openSaveWorkflowTemplate(",
        "saveCustomWorkflowTemplate()",
        "editWorkflowTemplate(",
        "deleteWorkflowTemplate(",
        "exportWorkflowTemplate(",
        "importWorkflowTemplateFile(",
        "workflowTemplateEditingStages",
        "expected_version:existing?.template_version",
        "/api/v1/workflow-templates/import",
        "wfTemplateImportFile",
    ]:
        assert marker in HTML, f"missing custom Workflow template UI integration: {marker}"
    assert "Promise.all((rows.items||[]).map(x=>api('/api/v1/workflow-templates/'" in HTML
    assert "workflowTemplateAll().find(x=>x.id===id)" in HTML


def test_workflow_designer_renders_visual_graph_with_forward_and_rollback_edges():
    for marker in [
        "function renderWorkflowGraph(stages)",
        "wf-graph-canvas",
        "wf-graph-links",
        "wf-canvas-node",
        "wfArrowBack",
        "back-edge",
        "marker-end=",
        "点击节点可编辑阶段",
        "Workflow 阶段连接关系",
        "openGateDesigner(",
    ]:
        assert marker in HTML, f"missing visual Workflow canvas capability: {marker}"


def test_workflow_api_integrates_typed_node_config_with_legacy_compatibility():
    assert "node_config:dict=Field(default_factory=dict)" in MAIN
    assert "validate_workflow_node_config(stage['key'],stage.get('node_config'))" in MAIN
    assert "validate_workflow_node_config(stage.get('key',''),stage.get('node_config'))" in MAIN
    assert "normalized_stage['node_config']=node_config" in MAIN
    assert "Stored Workflow node configuration is invalid" in MAIN
    assert "Project manager or platform administrator required" in MAIN


def test_workflow_node_config_panel_supports_typed_nodes_and_artifact_contracts():
    for marker in [
        "function workflowNodeConfigForStage(",
        "function renderWorkflowNodeConfigEditor(",
        "wfNodeType",
        "wfAgentProfile",
        "wfScriptRegistry",
        "wfConditionRules",
        "wfSubworkflowId",
        "wfNodeInputs",
        "wfNodeOutputs",
        "stage.node_config=nodeConfig",
        "!applyWorkflowStageEditor()",
        "不执行表达式或脚本",
    ]:
        assert marker in HTML, f"missing Workflow node configuration UI: {marker}"

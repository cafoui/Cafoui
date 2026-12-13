"""Tests de l'interface de Kpanlingan (module 6) : l'IA est simulée, aucun appel réseau."""

import pytest
from qgis.core import QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, QTimer

from cafoui.assistant import credentials
from cafoui.assistant.client import AssistantUnavailable
from cafoui.assistant.plan import DONE, FAILED, PENDING, SKIPPED
from cafoui.core.layers import LoadedLayer
from cafoui.ui.assistant_panel import HANDED_OFF, AssistantSettingsDialog
from cafoui.ui.main_window import MainWindow
from tests import data_factory as factory
from tests.data_factory import square
from tests.test_assistant import FakeTransport, answer, step

MASTER_PASSWORD = "mot-de-passe-principal"  # le même que dans test_assistant.py


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    win.add_loaded_layers([LoadedLayer(factory.memory_parcels())])
    win.add_loaded_layers([LoadedLayer(factory.memory_polygons(
        [(square(434_000, 703_000, 4000), ["Cotonou"]),
         (square(429_000, 703_000, 2000), ["Abomey-Calavi"])], name="communes"))])
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    for layer in win.project.mapLayers().values():
        if layer.isEditable():
            layer.rollBack()
    win.assistant_panel.shutdown()
    sip.delete(win)
    qgis_app.processEvents()


def use_fake_ai(panel, *responses) -> FakeTransport:
    transport = FakeTransport(*responses)
    panel.conversation._transport_factory = lambda: transport
    panel.conversation._transport = None
    return transport


def _wait(signals, condition, timeout_ms=10000) -> None:
    if condition():
        return
    loop = QEventLoop()
    for signal in signals:
        signal.connect(lambda *args: QTimer.singleShot(0, loop.quit))
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()


def ask(panel, request: str):
    """Envoie une demande et attend le plan (ou l'échec)."""
    panel.request_edit.setPlainText(request)
    assert panel.send_request()
    _wait([panel.plan_ready, panel.request_failed], lambda: not panel.is_busy())
    assert not panel.is_busy()
    return panel.plan


def wait_steps(panel) -> None:
    """Attend la fin des géotraitements lancés en arrière-plan."""
    for _ in range(20):
        if not panel.runner.is_running() and not panel._running_all:
            return
        _wait([panel.step_finished], lambda: False, timeout_ms=10000)


# ----------------------------------------------------------------------
def test_plan_then_run_all(window, qgis_app):
    panel = window.assistant_panel
    transport = use_fake_ai(panel, answer(message="Tampon, découpe, superficie.", steps=[
        step("buffer", layer="parcelles", distance=100, explanation="Zone de 100 m."),
        step("clip", layer="@1", overlay="communes"),
        step("statistics", layer="@2", expression="$area / 10000"),
        step("zoom", layer="@2"),
    ]))
    window.show_assistant()
    plan = ask(panel, "Tampon de 100 m autour des parcelles, gardé dans les communes")
    assert len(transport.calls) == 1
    assert panel.message_label.text() == "Tampon, découpe, superficie."
    assert len(panel.step_widgets) == 4
    first = panel.step_widgets[0]
    assert first.title_label.text().startswith("<b>1.</b>")
    assert first.explanation_label.text() == "Zone de 100 m."
    assert first.edit_button.isVisibleTo(first)
    assert not panel.step_widgets[3].edit_button.isVisibleTo(panel.step_widgets[3])
    assert panel.run_all_button.isEnabled()
    # Rien n'est exécuté avant le clic.
    assert len(window.project.mapLayers()) == 2

    before = window.canvas.extent()
    panel.run_all_button.click()
    wait_steps(panel)
    assert [s.status for s in plan.steps] == [DONE] * 4
    assert len(window.project.mapLayers()) == 4
    assert panel.outputs[2].featureCount() == 3
    assert panel.result_table.isVisibleTo(panel)
    assert panel.result_table.item(0, 0).text() == "Effectif"
    assert "Effectif\t3" in panel.table_text()
    assert window.canvas.extent() != before          # zoom sur le résultat
    assert not panel.run_all_button.isEnabled()
    assert "ajoutée à la carte" in panel.step_widgets[0].state_label.text()


def test_question_and_follow_up(window):
    panel = window.assistant_panel
    transport = use_fake_ai(
        panel,
        answer(kind="question", message="Quelle distance de tampon voulez-vous ?"),
        answer(message="Tampon de 300 m.", steps=[step("buffer", layer="parcelles",
                                                       distance=300)]))
    plan = ask(panel, "Fais un tampon autour des parcelles")
    assert plan.kind == "question"
    assert "Quelle distance" in panel.message_label.text()
    assert panel.step_widgets == [] and not panel.run_all_button.isVisibleTo(panel)
    plan = ask(panel, "300 m")
    assert plan.steps[0].arguments["distance"] == 300
    # La seconde demande garde l'historique : question puis réponse.
    assert [m["role"] for m in transport.calls[1]] == ["user", "assistant", "user"]
    panel.new_button.click()
    assert panel.conversation.history == [] and panel.plan is None


def test_errors_are_shown_cleanly(window):
    panel = window.assistant_panel
    panel.request_edit.setPlainText("   ")
    assert not panel.send_request()
    assert "Écrivez d'abord" in panel.status_label.text()

    use_fake_ai(panel, AssistantUnavailable("Pas de connexion Internet : Kpanlingan a besoin "
                                            "d'Internet."))
    assert ask(panel, "Tampon de 50 m") is None
    assert "Pas de connexion Internet" in panel.status_label.text()
    assert panel.send_button.isEnabled() and panel.busy_bar.isHidden()
    assert panel.conversation.history == []


def test_run_all_stops_at_first_error_and_remove(window):
    panel = window.assistant_panel
    use_fake_ai(panel, answer(steps=[
        step("buffer", layer="parcelles", distance=10),
        step("clip", layer="@1", overlay="communes"),
        step("zoom", layer="@2"),
        step("zoom", layer="communes"),
    ]))
    plan = ask(panel, "…")
    panel.remove_step(4)
    assert plan.steps[3].status == SKIPPED
    assert not panel.step_widgets[3].buttons_row.isVisibleTo(panel.step_widgets[3])
    assert panel.run_step(1)
    wait_steps(panel)
    # Le résultat de l'étape 1 est retiré de la carte avant la suite.
    window.project.removeMapLayer(panel.outputs[1].id())
    panel.run_all()
    wait_steps(panel)
    assert plan.steps[1].status == FAILED and plan.steps[2].status == PENDING
    assert "retiré de la carte" in panel.step_widgets[1].state_label.text()
    assert "L'étape 2 a échoué" in panel.status_label.text()


def test_cancelled_export_keeps_step_pending(window):
    panel = window.assistant_panel
    use_fake_ai(panel, answer(steps=[step("export_layer", layer="parcelles", format="gpkg")]))
    plan = ask(panel, "Exporte les parcelles")
    panel.ask_path = lambda kind, suggested: ""
    assert not panel.run_step(1)
    assert plan.steps[0].status == PENDING
    assert "Annulée" in panel.step_widgets[0].state_label.text()


def test_edit_step_opens_filled_tool(window):
    panel = window.assistant_panel
    use_fake_ai(panel, answer(steps=[
        step("buffer", layer="communes", distance=250, merge=True),
        step("zoom", layer="@1"),
    ]))
    plan = ask(panel, "…")
    assert panel.edit_step(1)
    assert plan.steps[0].status == HANDED_OFF
    geo = window.geoprocessing_panel
    assert geo.isVisibleTo(window)
    values = geo.form.values()
    assert values["input"].name() == "communes"
    assert values["distance"] == 250 and values["dissolve"] is True
    # L'utilisateur ajuste puis exécute dans le panneau Géotraitement.
    geo.form.widgets["distance"].setValue(400)
    assert geo.run()
    _wait([geo.runner.finished, geo.runner.failed], lambda: not geo.runner.is_running())
    assert plan.steps[0].status == DONE
    assert panel.outputs[1].name() in panel.step_widgets[0].state_label.text()
    assert panel.run_step(2) and plan.steps[1].status == DONE


def test_new_project_clears_plan(window):
    panel = window.assistant_panel
    use_fake_ai(panel, answer(steps=[step("zoom", layer="parcelles")]))
    ask(panel, "Zoome sur les parcelles")
    window.new_project()
    assert panel.plan is None and panel.step_widgets == []
    assert panel.conversation.history == []


def test_settings_dialog_saves_and_forgets_key(window, monkeypatch):
    dialog = AssistantSettingsDialog(window.assistant_panel)
    assert not dialog.forget_button.isEnabled()
    dialog.key_edit.setText("sk-ant-essai")
    if dialog.password_edit.isEnabled():
        dialog.password_edit.setText(MASTER_PASSWORD)
        dialog.confirm_edit.setText(MASTER_PASSWORD)
    assert dialog.save()
    assert credentials.load_api_key() == "sk-ant-essai"
    assert dialog.key_edit.text() == "" and dialog.forget_button.isEnabled()
    dialog.forget()
    assert not credentials.has_saved_key() and dialog.changed
    dialog.deleteLater()

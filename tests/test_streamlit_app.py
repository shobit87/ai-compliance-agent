"""Import smoke test for the Streamlit front end."""

from importlib import reload


def test_streamlit_module_exposes_main():
    import ai_compliance_agent.streamlit_app as streamlit_app

    assert hasattr(reload(streamlit_app), "main")

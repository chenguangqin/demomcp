from strands import Agent
from strands.models import BedrockModel

from agent import reset_agent


def test_reset_agent_clears_messages_and_plugin_state():
    agent = Agent(
        model=BedrockModel(model_id="us.anthropic.claude-sonnet-4-6"),
        callback_handler=None,
    )
    agent.messages.append({"role": "user", "content": [{"text": "test"}]})
    agent.state.set("agent_skills", {"activated_skills": ["data-investigation"]})

    reset_agent(agent)

    assert agent.messages == []
    assert agent.state.get() == {}

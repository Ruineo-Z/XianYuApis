.PHONY: run debug test lint clean

# 默认启动闲鱼消息监听服务
run:
	uv run python goofish_live.py

# 启动调试监听器（打印所有 WebSocket 事件）
debug:
	uv run python debug_listener.py

# 运行测试
test:
	uv run pytest tests/ -v

# 运行测试（指定文件）
test-agent:
	uv run pytest tests/test_agent.py -v

# 代码格式检查
lint:
	uv run python -m py_compile goofish_live.py agent.py
	uv run python -m py_compile debug_listener.py
	uv run python -m py_compile storage/messages.py

# 清理缓存
clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
	rm -rf .pytest_cache

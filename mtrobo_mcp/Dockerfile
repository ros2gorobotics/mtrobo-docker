# mtrobo_mcp: the robot image + the Python MCP SDK in a venv that still sees rclpy and the ROS messages.
# Built only when the "mcp" compose profile is on (COMPOSE_PROFILES=mcp in .env).
FROM ghcr.io/ros2gorobotics/mtrobo-docker:jazzy
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-venv tesseract-ocr tesseract-ocr-tha tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv --system-site-packages /opt/mcp-venv \
 && /opt/mcp-venv/bin/pip install --no-cache-dir "mcp==2.4.0"
USER ros
ENV PATH=/opt/mcp-venv/bin:$PATH
COPY --chown=ros:ros robot.py mtrobo_mcp.py /opt/mtrobo_mcp/
CMD ["python3", "/opt/mtrobo_mcp/mtrobo_mcp.py"]

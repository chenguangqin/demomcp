# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "mcp",
#     "duckdb",
#     "pandas",
# ]
# ///

from mcp.server import FastMCP
import duckdb
import pandas as pd
from pathlib import Path
import re
import os

mcp = FastMCP("DuckDB CSV Server")

# 全局数据库连接
conn = duckdb.connect(":memory:")
table_mapping = {}

def sanitize_table_name(filename):
    """将文件名转换为有效的表名"""
    name = Path(filename).stem
    return re.sub(r'[^a-zA-Z0-9_]', '_', name)

def load_csv_files():
    """加载datasets目录下的所有CSV文件"""
    datasets_dir = Path(os.environ.get("DATASETS_DIR", "datasets"))
    if not datasets_dir.exists():
        return
    
    for csv_file in datasets_dir.glob("*.csv"):
        table_name = sanitize_table_name(csv_file.name)
        try:
            conn.execute(f"CREATE TABLE {table_name} AS SELECT * FROM read_csv_auto('{csv_file}')")
            table_mapping[table_name] = str(csv_file)
        except Exception as e:
            print(f"Error loading {csv_file}: {e}")

# 启动时加载CSV文件
load_csv_files()

@mcp.tool(description="列出所有可用的数据表")
def list_tables() -> dict:
    """列出所有可用的数据表及其对应的CSV文件路径"""
    return {"tables": table_mapping}

@mcp.tool(description="获取指定表的结构信息")
def describe_table(table_name: str) -> dict:
    """获取表的列信息和示例数据"""
    if table_name not in table_mapping:
        return {"error": f"Table '{table_name}' not found"}
    
    try:
        # 获取表结构
        schema = conn.execute(f"DESCRIBE {table_name}").fetchall()
        columns = [{"name": row[0], "type": row[1]} for row in schema]
        
        # 获取示例数据
        sample = conn.execute(f"SELECT * FROM {table_name} LIMIT 3").fetchall()
        
        return {
            "table_name": table_name,
            "columns": columns,
            "sample_data": sample
        }
    except Exception as e:
        return {"error": str(e)}

@mcp.tool(description="执行SQL查询")
def query_data(sql: str) -> dict:
    """执行SQL查询并返回结果"""
    # 简单的安全检查，只允许SELECT语句
    if not sql.strip().upper().startswith("SELECT"):
        return {"error": "Only SELECT queries are allowed"}
    
    try:
        result = conn.execute(sql).fetchall()
        columns = [desc[0] for desc in conn.description]
        
        return {
            "columns": columns,
            "data": result,
            "row_count": len(result)
        }
    except Exception as e:
        return {"error": str(e)}

@mcp.tool(description="获取表的统计信息")
def get_table_stats(table_name: str) -> dict:
    """获取表的行数、列数等统计信息"""
    if table_name not in table_mapping:
        return {"error": f"Table '{table_name}' not found"}
    
    try:
        # 获取行数
        row_count = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
        
        # 获取列数
        col_count = conn.execute(f"SELECT COUNT(*) FROM information_schema.columns WHERE table_name = '{table_name}'").fetchone()[0]
        
        return {
            "table_name": table_name,
            "row_count": row_count,
            "column_count": col_count,
            "csv_file": table_mapping[table_name]
        }
    except Exception as e:
        return {"error": str(e)}

if __name__ == "__main__":
    mcp.run(transport="stdio")
import argparse
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


def main() -> None:
    parser = argparse.ArgumentParser(description="调用本机的 /hello 接口")
    parser.add_argument("name", help="要打招呼的名字")
    args = parser.parse_args()
    query = urlencode({"name": args.name})

    try:
        with urlopen(f"http://127.0.0.1:8000/hello?{query}", timeout=5) as response:
            print(response.read().decode("utf-8"))
    except HTTPError as error:
        parser.exit(1, f"/hello 接口返回 HTTP {error.code}\n")
    except (URLError, TimeoutError) as error:
        parser.exit(1, f"无法连接 /hello 接口：{error}\n")


if __name__ == "__main__":
    main()

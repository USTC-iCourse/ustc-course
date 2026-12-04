# USTC 评课社区

USTC 评课社区是使用 Python 3 + Flask + SQLAlchemy 开发的 Web 系统。

## 安装

安装此系统前，请首先安装：

1. Python 3
2. MySQL 5.7+
3. Nginx

### 配置和创建数据库

在 MySQL 配置文件（如 ```/etc/mysql/my.cnf```）末尾加入如下几行，重启数据库（如 ```service mysql restart```）。

这几行的作用是：

- 设置数据库使用 utf8mb4 作为默认连接字符集和存储字符集，以免出现乱码，并且支持 emoji。
- 全文搜索相关的几行（```innodb_ft_*```、```ft_*```）现在只是历史遗留，搜索已不再使用 MySQL 全文索引（见下文「搜索索引」），保留无害。

```
[client]
default-character-set=utf8mb4
[mysql]
default-character-set=utf8mb4
[mysqld]
collation-server = utf8mb4_unicode_ci
init-connect='SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci'
character-set-server = utf8mb4
innodb_ft_min_token_size = 1
ft_min_word_len = 1
innodb_ft_enable_stopword = OFF
ft_stopword_file = ''
```

然后创建数据库：```mysql -u root -p``` 进入 mysql 控制台。

```CREATE DATABASE icourse;```
创建数据库成功的话，会提示 Query OK...

对于 MySQL 版本 < 8.0:
```GRANT ALL ON icourse.* to 'ustc_course'@'localhost' identified by 'ustc_course';```

对于 MySQL 版本 >= 8.0:
```
CREATE USER 'ustc_course'@'localhost' identified by 'ustc_course';
GRANT ALL ON icourse.* to 'ustc_course'@'localhost';
```
这一步是创建数据库用户 ustc_course 并授予访问 icourse 数据库的权限。该用户密码是 ustc_course，生产环境上请换用强密码。

### Python 依赖及系统设置

安装 Python 依赖库：```pip3 install -r requirements.txt```。其中 ```requirements.txt``` 是版本库根目录下的文件。

如果 pip3 过程中出现错误，可能是缺少编译这些 Python 库所需的依赖。在 Ubuntu/Debian 系统上，可以 ```apt-get install python3-dev libxslt1-dev libxml2-dev libmysqlclient-dev```

修改系统配置文件 ```config/default.py```。

* ```DEBUG``` 开关用于标识是否启用调试模式。
* ```SERVER_NAME``` 设置服务器域名，若域名未确定则可设为 None。
* ```SECRET_KEY``` 是用于验证 cookie 的加密密钥，填入一个随机字符串。
* ```SQLALCHEMY_DATABASE_URI``` 是数据库连接信息，格式为 ```mysql+mysqldb://用户名:密码@数据库地址/数据库名?charset=utf8mb4```。
* ```MAIL_*``` 是外发邮件的发件人信息。
* ```UPLOAD_FOLDER``` 是头像、用户上传的附件等存储的地方。在生产服务器上需要有足够大的剩余空间，并定期备份。
* ```MAX_CONTENT_LENGTH``` 是上传文件的最大大小。

初始化数据库：```python -m tests.init_db```，如果没有报错就初始化成功了。

### 搜索索引

搜索不走数据库，而是使用 ```app/search``` 自己构建的索引文件（内存映射，所有
worker 共享一份）。首次部署和导入课程后都需要构建：

```console
PYTHONPATH=. python3 -m app.search.builder
```

生成的文件在 ```data/search-index/```（可用 ```SEARCH_INDEX_DIR``` 改位置）。
索引未构建时搜索会返回 503。

新发布和修改的点评不必等待重建：```app/search/delta.py``` 会直接从数据库读取
自上次构建以来变化的行，因此点评索引每天重建一次即可（见 ```app/search/builder.py``` 中的 ```MAX_AGE```）。

课程索引没有这套机制，所以修改课程教师、或导入课程目录时，代码会调用
```app.search.builder.request_rebuild()``` 请求重建，定时器会在几分钟内执行
（见 ```ustc-course-search-index.timer```）。索引的运维（重建节奏、磁盘占用、
定时器故障排查）详见 ```deploy/README.md```。

### 配置 Nginx

如果您已经安装了其他 Web 服务器（如 Apache）或者已经有 Nginx 配置，请参考 ```tests/conf/nginx-config``` 来修改。

如果是刚刚安装的 nginx，可以直接使用如下配置文件：

1. ```cp tests/conf/nginx-config /etc/nginx/sites-available/default```
2. ```sudo service mysql restart```

运行 ```./run.py```，访问 ```http://localhost``` 即可以 debug 模式开始运行此系统。

如果出现问题，请首先看 ```./run.py``` 的终端有无输出，如果没有，则是 nginx 的问题，可以访问 ```http://localhost:8080``` 来测试；如果 Python 有报异常，则可根据异常信息排查。

在生产服务器上，需要把 nginx 配置文件（```/etc/nginx/sites-available/default```）中的 8080 替换成 3000，把 ```config/default.py``` 和 ```run.py``` 中的 ```DEBUG=True``` 改为 ```DEBUG=False```。

### 数学公式 (MathJax)

MathJax 仓库使用 submodules 形式引入，如果需要调试/部署数学公式支持，需要运行以下命令：

```console
git submodule update --init --recursive
```

### 富文本编辑器 (CKEditor 5)

相关内容详见 [app/static/ckeditor5/README.md](app/static/ckeditor5/README.md)。

## 开发

请首先学习 Flask + SQLAlchemy 的 Web 开发。系统的主要文件在 app 目录下，

* forms 是表单验证
* models 是 ORM 类
* static 是静态文件，由 nginx 直接返回给用户
* templates 是页面模板
* views 是各种功能的业务逻辑
* search 是搜索引擎（分词与归一化、索引格式、检索与排序），入口是 ```app/search/service.py```
* utils.py 是工具函数

搜索相关的测试：

```console
PYTHONPATH=. python3 tests/test_search_text.py       # 归一化与分词，不需要数据库
PYTHONPATH=. python3 tests/test_search_segment.py    # 索引文件格式，不需要数据库
PYTHONPATH=. python3 tests/test_search_engine.py     # 召回率、排序、权限、延迟
PYTHONPATH=. python3 tests/test_search_freshness.py  # 新发布/修改/隐藏的点评
PYTHONPATH=. python3 tests/search_benchmark.py       # 延迟与召回率基准
```

## License

AGPLv3（不包含 `app/static/` 下的第三方库，它们使用各自的许可证，例如 CKEditor 5 为 GPL-2.0-or-later，Apache ECharts 为 Apache-2.0）

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <http://www.gnu.org/licenses/>.

### 第三方代码

* `app/static/js/course-materials.js`（课程页「点评中的文件与链接」面板）改编自
  [USTC Icourse Helper](https://github.com/quantai1314/ustc-icourse-helper) v1.5.3
  （quantai1314，基于 PRO's USTC Helper），以 GPL-3.0 授权，完整许可证见
  `licenses/ustc-icourse-helper-GPL-3.0.txt`。依 GPL-3.0 第 13 条与 AGPLv3
  第 13 条，该文件与本项目组合发布；该文件本身仍适用 GPL-3.0，文件头保留了来源与修改说明。

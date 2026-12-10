from flask import Blueprint, jsonify, request, redirect, render_template, abort, url_for
from markupsafe import Markup
from flask_login import login_required, current_user
from app.models import Review, ReviewComment, ReviewCommentAlias, User, Course, ImageStore, Notification
from app.models import ReviewCommentHistory, ThirdPartySigninHistory
from app.forms import ReviewCommentForm
from app.utils import rand_str, handle_upload, validate_username, validate_email_parts, email_identity_warning, strip_hidden_chars, trusted_signin_callback
from app.utils import editor_parse_at
from app.utils import send_block_review_email, send_unblock_review_email
from app.utils import send_review_author_profile_email
from app.views.review import record_review_history
from app.views.review import async_update_course_summary
from flask_babel import gettext as _
from app import app, db, limiter
from app.db_locking import retry_on_lock_conflict
from sqlalchemy.orm import lazyload
import hashlib
import urllib
import re
import os
import logging
from datetime import datetime, timedelta

api = Blueprint('api',__name__)
logger = logging.getLogger(__name__)


@api.route('/review/upvote/',methods=['POST'])
@login_required
@retry_on_lock_conflict
def review_upvote():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.with_for_update().get(review_id)
        if review:
            ok,message = review.upvote()
            if ok and current_user != review.author:
                review.author.notify('upvote', review)
            return jsonify(ok=ok,message=message, count=review.upvote_count)
        else:
            return jsonify(ok=False,message="The review doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")

@api.route('/review/cancel_upvote/',methods=['POST'])
@login_required
@retry_on_lock_conflict
def review_cancel_upvote():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.with_for_update().get(review_id)
        if review:
            ok,message = review.cancel_upvote()
            if ok:
                Notification.remove(current_user, review.author, 'upvote')
            return jsonify(ok=ok,message=message, count=review.upvote_count)
        else:
            return jsonify(ok=False,message="The review doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")


def record_review_comment_history(comment, operation, commit=True):
    history = ReviewCommentHistory()
    history.review_id = comment.review_id
    history.author_id = comment.author_id
    history.content = comment.content
    history.anonymous_number = comment.anonymous_number
    history.reply_to_id = comment.reply_to_id

    history.comment_id = comment.id
    history.operation = operation
    if current_user and current_user.is_authenticated:
        history.operation_user_id = current_user.id

    if commit:
        history.add()
    return history


@api.route('/review/new_comment/',methods=['POST'])
@login_required
@retry_on_lock_conflict
def review_new_comment():
    if current_user.is_blocked_now:
        return jsonify(ok=False, message="您已经被禁言")
    form = ReviewCommentForm(formdata=request.form)
    if not form.validate_on_submit():
        return jsonify(ok=False,message=('表单验证出错：' + str(form.errors)))
    if len(form.content.data) > 500:
        return jsonify(ok=False, message="评论太长了，不能超过 500 字哦")
    content = Markup.escape(strip_hidden_chars(form.content.data))
    content, mentioned_users = editor_parse_at(content)

    review = locked_review(form.review_id.data)
    if review is None:
        return jsonify(ok=False, message="点评不存在")
    target = None
    if form.reply_to_id.data is not None:
        target = (ReviewComment.query.filter_by(id=form.reply_to_id.data, review_id=review.id)
                  .with_for_update().first())
        if target is None:
            return jsonify(ok=False, message="要回复的评论已删除或不属于这条点评")

    comment = ReviewComment(reply_to_id=form.reply_to_id.data)
    if form.is_anonymous.data:
        comment.anonymous_number = ReviewCommentAlias.number_for(review.id, current_user.id)
    comment.add(review, content, commit=False)
    db.session.add(record_review_comment_history(comment, 'create', commit=False))

    # A direct reply takes precedence when the same person is also mentioned
    # or wrote the review. Notify each person once and skip the sender.
    recipients = {review.author: 'comment'}
    recipients.update((user, 'mention') for user in mentioned_users)
    if target is not None:
        recipients[target.author] = 'reply'
    recipients.pop(current_user._get_current_object(), None)
    # Acquire unread-counter locks in the same order across discussions.
    for user in sorted(recipients, key=lambda recipient: recipient.id):
        user.notify(recipients[user], comment, commit=False)
    db.session.commit()
    for user in recipients:
        user.clear_notification_cache()
    return jsonify(ok=True, message="Success!", content=content)


def locked_review(review_id):
    # Serialize comment writes per discussion without locking eagerly joined
    # users or loading the entire comment list.
    return (Review.query.options(lazyload('*')).filter_by(id=review_id)
            .populate_existing().with_for_update().first())


@api.route('/review/delete_comment/',methods=['POST'])
@login_required
@retry_on_lock_conflict
def delete_comment():
    comment_id = request.values.get('comment_id')
    if comment_id:
        review_id = db.session.query(ReviewComment.review_id).filter_by(id=comment_id).scalar()
        review = locked_review(review_id) if review_id is not None else None
        comment = ReviewComment.query.filter_by(id=comment_id, review=review).with_for_update().first()
        if comment:
            if comment.author == current_user or current_user.is_admin:
                db.session.add(record_review_comment_history(comment, 'delete', commit=False))
                ok,message = comment.delete()
                return jsonify(ok=ok,message=message)
            else:
                return jsonify(ok=False,message="Forbidden")
        else:
            return jsonify(ok=False,message="The comment doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")

@api.route('/review/author_profile/', methods=['POST'])
@login_required
def review_author_profile():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.get(review_id)
        if review:
            if current_user.is_admin:
                author = review.author
                if not author:
                    return jsonify(ok=False, message="The review has no author.")
                last_signin = (ThirdPartySigninHistory.query
                        .filter_by(user_id=author.id)
                        .order_by(ThirdPartySigninHistory.signin_time.desc())
                        .first())
                info = {
                    'review_id': review.id,
                    'review_url': url_for('course.view_course', course_id=review.course_id,
                                          _external=True, _scheme='https') + '#review-' + str(review.id),
                    'course_name': review.course.name,
                    'publish_time': review.publish_time,
                    'update_time': review.update_time,
                    'is_anonymous': review.is_anonymous,
                    'author_id': author.id,
                    'author_username': author.username,
                    'author_email': author.email,
                    'register_time': author.register_time,
                    'last_login_time': author.last_login_time,
                    'last_third_party_signin': {
                        'from_app': last_signin.from_app,
                        'signin_time': last_signin.signin_time,
                    } if last_signin else None,
                    'requested_by': current_user.username + ' (ID ' + str(current_user.id) + ')',
                }
                try:
                    send_review_author_profile_email(info)
                except Exception:
                    logger.exception('Failed to send review author profile email')
                    return jsonify(ok=False, message="邮件发送失败，请稍后重试")
                logger.info('Admin %s (ID %s) requested author profile of review %s',
                            current_user.username, current_user.id, review.id)
                return jsonify(ok=True, message="作者资料已发送至管理员邮箱")
            else:
                return jsonify(ok=False, message="Forbidden")
        else:
            return jsonify(ok=False, message="The review doesn't exist.")
    else:
        return jsonify(ok=False, message="A id must be given")

@api.route('/review/block/', methods=['POST'])
@login_required
@retry_on_lock_conflict
def block_review():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.with_for_update().get(review_id)
        if review:
            if current_user.is_admin:
                ok,message = review.block()
                if ok:
                    review.course.update_rate()
                    review.author.notify('block-review', review)
                    send_block_review_email(review)
                    record_review_history(review, 'block')
                    async_update_course_summary(review.course, update_immediately=True)
                return jsonify(ok=ok,message=message)
            else:
                return jsonify(ok=False,message="Forbidden")
        else:
            return jsonify(ok=False,message="The review doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")

@api.route('/review/unblock/', methods=['POST'])
@login_required
@retry_on_lock_conflict
def unblock_review():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.with_for_update().get(review_id)
        if review:
            if current_user.is_admin:
                ok,message = review.unblock()
                if ok:
                    review.course.update_rate()
                    review.author.notify('unblock-review', review)
                    send_unblock_review_email(review)
                    record_review_history(review, 'unblock')
                    async_update_course_summary(review.course, update_immediately=True)
                return jsonify(ok=ok,message=message)
            else:
                return jsonify(ok=False,message="Forbidden")
        else:
            return jsonify(ok=False,message="The review doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")

@api.route('/review/hide/', methods=['POST'])
@login_required
@retry_on_lock_conflict
def hide_review():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.with_for_update().get(review_id)
        if review:
            if current_user.is_authenticated and current_user == review.author:
                ok,message = review.hide()
                if ok:
                    review.course.update_rate()
                    record_review_history(review, 'hide')
                    async_update_course_summary(review.course, update_immediately=True)
                return jsonify(ok=ok,message=message)
            else:
                return jsonify(ok=False,message="Forbidden")
        else:
            return jsonify(ok=False,message="The review doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")

@api.route('/review/unhide/', methods=['POST'])
@login_required
@retry_on_lock_conflict
def unhide_review():
    review_id = request.values.get('review_id')
    if review_id:
        review = Review.query.with_for_update().get(review_id)
        if review:
            if current_user.is_authenticated and current_user == review.author:
                ok,message = review.unhide()
                if ok:
                    review.course.update_rate()
                    record_review_history(review, 'unhide')
                    async_update_course_summary(review.course)
                return jsonify(ok=ok,message=message)
            else:
                return jsonify(ok=False,message="Forbidden")
        else:
            return jsonify(ok=False,message="The review doesn't exist.")
    else:
        return jsonify(ok=False,message="A id must be given")

@api.route('/user/follow/', methods=['POST'])
@login_required
@retry_on_lock_conflict
def follow_user():
    user_id = request.values.get('user_id')
    user = User.query.with_for_update().get(user_id)
    if user:
        if user == current_user:
            return jsonify(ok=False, message='Cannot follow yourself')
        elif user in current_user.users_following:
            return jsonify(ok=False, message='You have already followed the specified user')
        current_user.follow(user)
        user.notify('follow', user)
        return jsonify(ok=True)
    else:
        return jsonify(ok=False, message='User does not exist')

@api.route('/user/unfollow/', methods=['POST'])
@login_required
@retry_on_lock_conflict
def unfollow_user():
    user_id = request.values.get('user_id')
    user = User.query.with_for_update().get(user_id)
    if user:
        if user == current_user:
            return jsonify(ok=False, message='Cannot follow yourself')
        elif user not in current_user.users_following:
            return jsonify(ok=False, message='You have not followed the specified user')
        current_user.unfollow(user)
        return jsonify(ok=True)
    else:
        return jsonify(ok=False, message='User does not exist')

def generic_upload(file, type):
    ok, message = handle_upload(file, type)
    if ok:
        url = '/uploads/' + type + 's/' + message
        return jsonify({
            "uploaded": 1,
            "url": url
        })
    else:
        return jsonify({
            "uploaded": 0,
            "error": {
                "message": message
            }
        })

# @api.route('/upload/image',methods=['POST'])
# @login_required
# @app.csrf.exempt
# def upload_image():
#     return generic_upload(request.files['upload'], 'image')

@api.route('/upload/file', methods=['POST'])
@login_required
@app.csrf.exempt
def upload_file():
    return generic_upload(request.files['upload'], 'file')



@api.route('/reg_verify', methods=['GET'])
@limiter.limit("20/minute")
def reg_verify():
    '''Live feedback for the signup form.

    Answers in three levels rather than two: an address can be perfectly valid
    and still be the wrong one, which is the whole failure this endpoint now
    exists to catch.  See utils.email_identity_warning.
    '''
    name = request.args.get('name')
    value = request.args.get('value', '')

    if name == 'username':
        result = validate_username(value)
        return jsonify(ok=(result == 'OK'),
                       message='' if result == 'OK' else result)
    elif name == 'email':
        domain = request.args.get('domain', '')
        result = validate_email_parts(value, domain)
        if result != 'OK':
            return jsonify(ok=False, message=result)
        warning = email_identity_warning(value.strip() + '@' + domain)
        return jsonify(ok=True, message='', warning=warning or '')
    return 'Invalid Request', 400

@api.route('/notifications/', methods=['POST'])
@login_required
def read_notifications():
    current_user.unread_notification_count = 0
    current_user.save()
    return jsonify(ok=True)


def record_3rdparty_signin_history(user_id, email, from_app, next_url, challenge, token):
    history = ThirdPartySigninHistory()
    history.user_id = user_id
    history.email = email
    history.from_app = from_app
    history.next_url = next_url
    history.challenge = challenge
    history.token = token
    history.signin_time = datetime.utcnow()
    history.verify_time = None

    history.add()


# successful 3rdparty signin will redirect to ${next_url}?challenge=${challenge}&date=${date}&email=${email}&status=200&token=${token}
# here, ${date} is in %Y-%m-%d %H:%M:%S format of server time.
# here, ${sign} is sha256("challenge=${challenge}&date=${date}&email=${email}&status=200")
# The 3rdparty site should also verify the date that it is not too early, and verify the challenge.
@api.route('/signin-3rdparty/', methods=['POST'])
def signin_3rdparty():
    if 'next_url' in request.form:
        next_url = request.form['next_url']
    else:
        abort(400, description='next_url parameter not specified')
    # Redirect destinations must be explicitly registered by an administrator.
    # Select the trusted configuration value rather than returning form input.
    next_url = trusted_signin_callback(next_url)
    if next_url is None:
        abort(400, description='Unregistered third-party redirect destination')
    if 'from_app' in request.form:
        from_app = request.form['from_app']
    else:
        abort(400, description='from_app parameter not specified')
    if 'challenge' in request.form:
        challenge = request.form['challenge']
    else:
        abort(400, description='challenge parameter not specified')

    if current_user.is_authenticated:
        user = current_user
        status = True
        confirmed = True
    else:
        user, status, confirmed = User.authenticate_email(request.form['email'], request.form['password'])
    if status and confirmed:
        date = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        quoted_date = urllib.parse.quote(date)
        quoted_email = urllib.parse.quote(user.email)
        auth_str = 'challenge=' + urllib.parse.quote(challenge) + '&date=' + quoted_date + '&email=' + quoted_email + '&status=200'

        token = hashlib.sha256(auth_str.encode('utf-8')).hexdigest()
        user.token_3rdparty = token
        user.save()
        record_3rdparty_signin_history(user.id, user.email, from_app, next_url, challenge, token)
        return redirect(next_url + '?' + auth_str + '&token=' + token)
    else:
        if not status:
            error = _('邮箱地址或密码错误！')
        else:
            error = _('账户未激活，请先点击邮箱里的激活链接激活账号')
        return render_template('signin-3rdparty.html', form=request.form, error=error, from_app=from_app, next_url=next_url, challenge=challenge)


@api.route('/example-3rdparty/landing/', methods=['GET'])
def example_3rdparty_landing():
    import string
    import random
    challenge = ''.join(random.choice(string.ascii_lowercase + string.digits) for _ in range(20))
    # here, we should store the challenge to the session, we skip for this example
    return render_template('example-3rdparty/landing.html', challenge=challenge)

@api.route('/example-3rdparty/verify/', methods=['GET'])
def example_3rdparty_verify():
    challenge = request.args.get('challenge')
    # here, we should verify the challenge against the session, we skip for this example
    date_str = request.args.get('date')
    date = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
    now = datetime.utcnow()
    if date > now:
        abort(400, description="Invalid date in the future")
    if (now - date).total_seconds() > 15 * 60:
        abort(400, description="Date is too early")
    email = request.args.get('email')
    token = request.args.get('token')

    from flask.helpers import url_for
    # for external site, should replace it by the actual URL
    verify_url = url_for('home.verify_3rdparty_signin', email=email, token=token, _external=True)

    error = None
    from urllib.request import urlopen
    from urllib.error import URLError, HTTPError
    try:
        resp = urlopen(verify_url)
    except HTTPError as e:
        error = 'Verification HTTP error code: ' + str(e.code)
    except URLError as e:
        error = 'Failed to reach verification server: ' + str(e.reason)
    except Exception as e:
        error = 'Unknown error: ' + str(e)
    return render_template('example-3rdparty/after_login.html', error=error)

@api.route('/block_user', methods=['POST'])
@login_required
def block_user():
    '''管理员禁言用户'''
    if not current_user.is_admin:
        message = '没有权限操作'
        return render_template('feedback.html', status=False, message=message)
    user_id = int(request.form.get('user_id'))
    block_days = int(request.form.get('block_days'))
    user = User.query.get(user_id)
    if not user or user.is_deleted:
        message = '用户不存在！'
        return jsonify(ok=False, message=message)
    if block_days <= 0:
        message = '没有指定封禁天数'
        return jsonify(ok=False, message=message)

    user.is_blocked = True
    user.blocked_time = datetime.utcnow()
    user.time_to_unblock = datetime.utcnow() + timedelta(days=block_days)
    user.save_without_edit()
    return jsonify(ok=True)

@api.route('/unblock_user', methods=['POST'])
@login_required
def unblock_user():
    '''管理员解除禁言用户'''
    if not current_user.is_admin:
        message = '没有权限操作'
        return jsonify(ok=False, message=message)
    user_id = int(request.form.get('user_id'))
    user = User.query.get(user_id)
    if not user or user.is_deleted:
        message = '用户不存在！'
        return jsonify(ok=False, message=message)

    user.is_blocked = False
    user.time_to_unblock = datetime.utcnow()
    user.save_without_edit()
    return jsonify(ok=True)


# The one-time search-token endpoint that used to live here is gone.
# It permitted reuse from the same address, so it never actually
# rate-limited anything, while making search impossible without
# JavaScript and search URLs impossible to share.  Search now runs
# against a memory-mapped index in single-digit milliseconds, so it
# needs no more protection than any other page.

from flask import url_for
from markupsafe import Markup
from datetime import datetime
from app import db
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import foreign, remote
import html2text
try:
    from flask_login import current_user
except:
    current_user=None

review_upvotes = db.Table('review_upvotes',
    db.Column('review_id', db.Integer, db.ForeignKey('reviews.id'), primary_key=True),
    db.Column('author_id', db.Integer, db.ForeignKey('users.id'), primary_key=True)
)

# When the reviewer wrote the review, relative to taking the course (issue #65).
# A review written before the grade is out cannot speak to grading, and one
# written without taking the course speaks to neither workload nor grading, so
# readers can weigh or filter reviews by this.  NULL: not stated (every review
# written before the field existed).
REVIEW_STAGES = {
    1: '未选课',        # audited, sat in, or only heard about it
    2: '学期中未出分',  # took it, grade not yet released
    3: '已出分',        # took it, grade released
}

class Review(db.Model):
    __tablename__ = 'reviews'
    id = db.Column(db.Integer,primary_key=True, unique=True)

    difficulty = db.Column(db.Integer,db.CheckConstraint('difficulty>=1 and difficulty<=3'))
    homework = db.Column(db.Integer,db.CheckConstraint('homework>=1 and homework<=3'))
    grading = db.Column(db.Integer,db.CheckConstraint('grading>=1 and grading<=3'))
    gain = db.Column(db.Integer,db.CheckConstraint('gain>=1 and gain<=3'))
    rate = db.Column(db.Integer,db.CheckConstraint('rate>=1 and rate<=10'))  #课程评分
    content = db.Column(LONGTEXT)

    publish_time = db.Column(db.DateTime(),default=datetime.utcnow)
    update_time = db.Column(db.DateTime(),default=datetime.utcnow)

    upvote_count = db.Column(db.Integer, default=0) #点赞数量
    comment_count = db.Column(db.Integer, default=0)

    upvote_users = db.relationship('User', backref='upvoted_reviews', secondary=review_upvotes)
    comments = db.relationship('ReviewComment', backref='review', lazy='joined', order_by='ReviewComment.publish_time')

    author = db.relationship('User', lazy='joined')
    author_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('courses.id'))
    term = db.Column(db.String(10), index=True)
    stage = db.Column(db.SmallInteger)  # key of REVIEW_STAGES, NULL if not stated

    is_anonymous = db.Column(db.Boolean, default=False)
    only_visible_to_student = db.Column(db.Boolean, default=False)
    is_hidden = db.Column(db.Boolean, default=False)
    is_blocked = db.Column(db.Boolean, default=False)
    filter_rule = db.Column(db.Text())
    #course: Course

    def add(self):
        '''create a new review'''
        if self.course and self.author:
            # Make sure that each user can only add one review for each course
            if self.author in self.course.review_users:
                return None
            self.course.review_users.append(self.author)
            db.session.add(self.course)
            db.session.add(self)
            db.session.commit()
            self.course.update_rate()
            return self
        return None

    def delete(self):
        if not self.id:
            return None
        self.course.review_users.remove(self.author)
        db.session.delete(self)
        db.session.commit()
        self.course.update_rate()

    def upvote(self,author=current_user):
        if author in self.upvote_users:
            return False,"The user has upvoted!"
        self.upvote_users.append(author)
        self.upvote_count = len(self.upvote_users)
        self.__save()
        return True,"Success!"

    def cancel_upvote(self,author=current_user):
        if author not in self.upvote_users:
            return (False,"The user has not upvoted!")
        self.upvote_users.remove(author)
        self.upvote_count = len(self.upvote_users)
        self.__save()
        return (True,"Success!")

    def is_upvoted(self, user=current_user):
        return user in self.upvote_users

    def block(self):
        self.is_blocked = True
        self.__save()
        return (True,"Success!")

    def unblock(self):
        self.is_blocked = False
        self.__save()
        return (True,"Success!")

    def hide(self):
        self.is_hidden = True
        self.__save()
        return (True,"Success!")

    def unhide(self):
        self.is_hidden = False
        self.__save()
        return (True,"Success!")

    # this will create a new object, do not use it for update
    def __save(self):
        db.session.add(self)
        db.session.commit()

    @classmethod
    def create(cls,**kwargs):
        course_id = kwargs.get('course_id')
        if course_id:
            course = Course.query.get(course_id)
            kwargs['course'] = course
        author_id = kwargs.get('author_id')
        if author_id:
            author = User.query.get(author_id)
            kwargs['author'] = author
        review = cls(**kwargs)
        review.__save()

    @property
    def url(self):
        return url_for('course.view_course', course_id=self.course_id) + '#review-' + str(self.id)

    @property
    def link(self):
        return Markup('<a href="' + self.url + '">') + Markup.escape(self.course.name) + Markup('</a>')

    @property
    def content_text(self):
        return html2text.html2text(self.content)

    @property
    def term_display(self):
        if self.term[4] == '1':
            return self.term[0:4] + '秋'
        elif self.term[4] == '2':
            return str(int(self.term[0:4])+1) + '春'
        elif self.term[4] == '3':
            return str(int(self.term[0:4])+1) + '夏'
        else:
            return '未知'

    @property
    def stage_display(self):
        return REVIEW_STAGES.get(self.stage)

    @property
    def difficulty_display(self):
        mapper = {1:'简单',
                2:'中等',
                3:'困难'}
        return mapper[self.difficulty]

    @property
    def homework_display(self):
        mapper = {1:'很少',
                2:'中等',
                3:'很多'}
        return mapper[self.homework]

    @property
    def grading_display(self):
        mapper = {1:'超好',
                2:'一般',
                3:'杀手',}
        return mapper[self.grading]

    @property
    def gain_display(self):
        mapper = {1:'很多',
                2:'一般',
                3:'没有'}
        return mapper[self.gain]


class ReviewCommentAlias(db.Model):
    __tablename__ = 'review_comment_aliases'
    review_id = db.Column(db.Integer, db.ForeignKey('reviews.id', ondelete='CASCADE'), primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    number = db.Column(db.Integer, nullable=False)
    __table_args__ = (db.UniqueConstraint('review_id', 'number', name='uq_review_comment_alias_number'),)

    @classmethod
    def number_for(cls, review_id, author_id):
        # The caller holds the review row lock, so numbers are assigned one
        # at a time per review. FOR UPDATE makes these current reads under
        # REPEATABLE READ; on MariaDB this needs innodb_snapshot_isolation
        # off (app/db_locking.py), otherwise they fail with error 1020 once
        # another comment commits after this request's snapshot was taken.
        # The unique (review_id, number) key backs this up.
        alias = cls.query.filter_by(review_id=review_id, author_id=author_id).with_for_update().first()
        if alias is None:
            last = (cls.query.filter_by(review_id=review_id)
                    .order_by(cls.number.desc()).with_for_update().first())
            alias = cls(review_id=review_id, author_id=author_id, number=last.number + 1 if last else 1)
            db.session.add(alias)
        return alias.number


class ReviewComment(db.Model):
    __tablename__ = 'review_comments'
    id = db.Column(db.Integer, primary_key=True, unique=True)
    review_id = db.Column(db.Integer, db.ForeignKey('reviews.id'))
    author_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    content = db.Column(db.Text)
    publish_time = db.Column(db.DateTime, default=datetime.utcnow)
    anonymous_number = db.Column(db.Integer)
    # Retain the original target ID when a comment is deleted, so the UI
    # can distinguish a reply to a deleted comment from a top-level comment.
    reply_to_id = db.Column(db.Integer)
    reply_to = db.relationship('ReviewComment', viewonly=True, uselist=False,
                               primaryjoin=lambda: foreign(ReviewComment.reply_to_id) == remote(ReviewComment.id))

    author = db.relationship('User')
    #:review: backref to Review

    @property
    def display_name(self):
        if self.anonymous_number is not None:
            return f'匿名 {self.anonymous_number}'
        return self.author.username

    def add(self,review,content,author=current_user, *, commit=True):
        self.content = content
        self.review = review
        self.author = author
        db.session.add(self)
        review.comment_count = (review.comment_count or 0) + 1
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        return True,"Success!"

    def delete(self):
        if self.review:
            review = self.review
            review.comment_count = max(0, (review.comment_count or 0) - 1)
        db.session.delete(self)
        db.session.commit()
        return True,"Success"

    @property
    def url(self):
        return url_for('course.view_course', course_id=self.review.course_id) + f'#review-comment-{self.id}'

    @property
    def link(self):
        return self.review.link


class ReviewHistory(db.Model):
    __tablename__ = 'review_history'
    __table_args__ = (db.Index('idx_course_author', 'course_id', 'author_id'),)
    id = db.Column(db.Integer,primary_key=True, unique=True)

    difficulty = db.Column(db.Integer)
    homework = db.Column(db.Integer)
    grading = db.Column(db.Integer)
    gain = db.Column(db.Integer)
    rate = db.Column(db.Integer)
    content = db.Column(LONGTEXT)

    publish_time = db.Column(db.DateTime, default=datetime.utcnow)
    update_time = db.Column(db.DateTime, default=datetime.utcnow)

    author_id = db.Column(db.Integer)
    course_id = db.Column(db.Integer)
    term = db.Column(db.String(10))
    stage = db.Column(db.SmallInteger)

    is_anonymous = db.Column(db.Boolean, default=False)
    only_visible_to_student = db.Column(db.Boolean, default=False)
    is_hidden = db.Column(db.Boolean, default=False)
    is_blocked = db.Column(db.Boolean, default=False)

    review_id = db.Column(db.Integer)
    operation_time = db.Column(db.DateTime, default=datetime.utcnow)
    operation_user_id = db.Column(db.Integer)
    operation = db.Column(db.String(20))

    def add(self):
        db.session.add(self)
        db.session.commit()


class ReviewCommentHistory(db.Model):
    __tablename__ = 'review_comment_history'
    id = db.Column(db.Integer, primary_key=True, unique=True)
    review_id = db.Column(db.Integer)
    author_id = db.Column(db.Integer)
    content = db.Column(db.Text)
    publish_time = db.Column(db.DateTime, default=datetime.utcnow)

    comment_id = db.Column(db.Integer)
    anonymous_number = db.Column(db.Integer)
    reply_to_id = db.Column(db.Integer)

    operation_time = db.Column(db.DateTime, default=datetime.utcnow)
    operation_user_id = db.Column(db.Integer)
    operation = db.Column(db.String(20))

    def add(self):
        db.session.add(self)
        db.session.commit()
